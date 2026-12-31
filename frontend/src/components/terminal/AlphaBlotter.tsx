"use client";

import { useMemo, useState } from "react";
import { addToWatchlist, removeFromWatchlist } from "@/lib/api";
import type {
  SelectedSymbolMeta,
  TerminalBottomItem,
  TerminalPick,
  TerminalRecommendations,
  WatchlistItem,
} from "./types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ArrowDown, ArrowUp, Plus, Search, ShieldCheck, X } from "lucide-react";
import { toast } from "sonner";
import {
  DecisionVerdictBadge,
  type DecisionBoardPayload,
  type DecisionItem,
} from "@/components/decision/DecisionVerdictBadge";

type BlotterMode = "desk" | "long" | "short" | "bottoms" | "watchlist";
type DeskSubMode = "buy_now" | "holdings" | "wait_dip" | "blocked";

function decisionToMeta(d: DecisionItem): SelectedSymbolMeta {
  return {
    ticker: d.ticker,
    price: d.price,
    changePct: d.change_pct,
    sector: d.sector || null,
    direction: d.holding ? `${d.holding.holding_action} · ${d.action_label}` : d.action_label,
    score: d.conviction_pct,
    tradePlan: {
      entry: d.trade_plan?.entry ?? d.price,
      stopLoss: d.trade_plan?.stop_loss ?? null,
      target1: d.trade_plan?.target_1 ?? null,
      target2: d.trade_plan?.target_2 ?? null,
      rrRatio: d.trade_plan?.rr_ratio ?? null,
    },
    swing: d.ml_10d_up_pct != null ? { prob_up_10d: d.ml_10d_up_pct } : null,
  };
}

const PB_SHORT_NAMES: Record<string, string> = {
  residual_mom: "Res Mom",
  mom_12_1: "12-1 Mom",
  aqr_tsmom: "TSMoM",
  aqr_century_trend: "Century",
  aqr_bab: "Low-Vol",
  high_52w: "52W High",
  turtle_donchian: "Turtle",
  worldquant_alpha: "WQ Alpha",
  reversal_5d: "5D Dip",
};

function formatPickStrategies(p: TerminalPick): string {
  const voters = p.playbook_consensus?.voters;
  if (voters && voters.length > 0) {
    const names = voters.map((v) => PB_SHORT_NAMES[v] || v).slice(0, 3);
    const extra = voters.length > 3 ? ` +${voters.length - 3}` : "";
    return `PB: ${names.join(" · ")}${extra}`;
  }
  const topSig = p.signals?.find((s) => s.weight > 0 || s.weight < 0)?.type;
  return topSig || p.setup_type || p.sector || "NSE";
}

function pickToMeta(p: TerminalPick): SelectedSymbolMeta {
  return {
    ticker: p.ticker,
    price: p.price,
    changePct: p.change_pct,
    rsi: p.rsi,
    sector: p.sector,
    direction: p.direction,
    score: p.score,
    tradePlan: p.trade_plan
      ? {
          entry: p.trade_plan.entry_limit ?? p.price,
          stopLoss: p.trade_plan.stop_loss,
          target1: p.trade_plan.target_1,
          target2: p.trade_plan.target_2,
          rrRatio: p.trade_plan.rr_ratio,
        }
      : undefined,
    supportResistance:
      p.near_support || p.near_resistance
        ? {
            support: p.near_support ?? undefined,
            resistance: p.near_resistance ?? undefined,
          }
        : undefined,
    orderBlock: p.order_block ?? null,
    flow: p.flow_confluence ?? null,
    swing: p.swing_forecast ?? null,
  };
}

function bottomToMeta(b: TerminalBottomItem): SelectedSymbolMeta {
  return {
    ticker: b.ticker,
    price: b.price,
    changePct: b.chg_pct,
    rsi: b.metrics?.rsi14 ?? null,
    sector: b.sector ?? null,
    direction: "BOTTOM BUY",
    score: b.bottom_score,
    tradePlan: {
      entry: b.price,
      stopLoss: b.trade_plan?.stop_loss ?? null,
      target1: b.trade_plan?.target_1 ?? null,
      target2: b.trade_plan?.target_2 ?? null,
      rrRatio: b.trade_plan?.rr_ratio ?? null,
    },
    supportResistance: {
      support: b.bottom_support ?? b.support_s1 ?? undefined,
      resistance: b.resistance_r1 ?? undefined,
    },
  };
}

function watchToMeta(w: WatchlistItem): SelectedSymbolMeta {
  return {
    ticker: w.ticker,
    price: w.price,
    changePct: w.change_percent,
    direction: w.entry_timing?.verdict || null,
    tradePlan: w.entry_timing
      ? {
          entry: w.entry_timing.entry_price,
          stopLoss: w.entry_timing.stop_loss,
          target1: w.entry_timing.target_1,
          target2: w.entry_timing.target_2,
          rrRatio: w.entry_timing.rr_ratio,
        }
      : undefined,
    supportResistance: {
      support: w.support?.level,
      resistance: w.resistance?.level,
    },
    orderBlock: w.order_block
      ? {
          bull: w.order_block.bull,
          side: w.order_block.side,
          bot: w.order_block.bot,
          top: w.order_block.top,
          status: w.order_block.status,
          quality: w.order_block.quality,
          ob_sl: w.order_block.ob_sl,
          dist_pct: w.order_block.dist_pct,
        }
      : null,
  };
}

export function AlphaBlotter({
  decisionBoard,
  loadingDecision,
  recs,
  bottoms,
  watchlist,
  loadingRecs,
  loadingBottoms,
  loadingWatch,
  activeTicker,
  onSelectSymbol,
  onOpenDecisionSheet,
  onWatchlistChanged,
}: {
  decisionBoard: DecisionBoardPayload | null;
  loadingDecision: boolean;
  recs: TerminalRecommendations | null;
  bottoms: TerminalBottomItem[];
  watchlist: WatchlistItem[];
  loadingRecs: boolean;
  loadingBottoms: boolean;
  loadingWatch: boolean;
  activeTicker: string;
  onSelectSymbol: (meta: SelectedSymbolMeta) => void;
  onOpenDecisionSheet: (item: DecisionItem) => void;
  onWatchlistChanged: () => void;
}) {
  const [mode, setMode] = useState<BlotterMode>("desk");
  const [deskSub, setDeskSub] = useState<DeskSubMode>("buy_now");
  const [buySub, setBuySub] = useState<"all" | "strong_buy" | "buy">("all");
  const [sellSub, setSellSub] = useState<"all" | "strong_sell" | "sell">("all");
  const [query, setQuery] = useState("");
  const [sortKey, setSortKey] = useState<"score" | "chg" | "ml" | "rr">("score");
  const [sortDesc, setSortDesc] = useState(true);
  const [addTicker, setAddTicker] = useState("");
  const [adding, setAdding] = useState(false);

  const watchSet = useMemo(() => new Set(watchlist.map((w) => w.ticker.toUpperCase())), [watchlist]);

  const deskRows = useMemo(() => {
    if (!decisionBoard) return [] as DecisionItem[];
    const q = query.trim().toUpperCase();
    const base =
      deskSub === "buy_now"
        ? decisionBoard.buy_now || []
        : deskSub === "holdings"
          ? decisionBoard.holdings_actions || []
          : deskSub === "wait_dip"
            ? decisionBoard.wait_pullback || []
            : [...(decisionBoard.avoids || []), ...(decisionBoard.conflicts || [])];
    const filtered = q
      ? base.filter((d) => d.ticker.toUpperCase().includes(q) || (d.sector || "").toUpperCase().includes(q))
      : base;
    if (sortKey === "chg") return [...filtered].sort((a, b) => cmpNum(a.change_pct, b.change_pct, sortDesc));
    if (sortKey === "ml") return [...filtered].sort((a, b) => cmpNum(a.ml_10d_up_pct, b.ml_10d_up_pct, sortDesc));
    if (sortKey === "rr") return [...filtered].sort((a, b) => cmpNum(a.trade_plan?.rr_ratio, b.trade_plan?.rr_ratio, sortDesc));
    return filtered;
  }, [decisionBoard, deskSub, query, sortKey, sortDesc]);

  const cmpNum = (av: number | null | undefined, bv: number | null | undefined, desc: boolean) => {
    const aOk = av != null && Number.isFinite(av);
    const bOk = bv != null && Number.isFinite(bv);
    if (!aOk && !bOk) return 0;
    if (!aOk) return 1;
    if (!bOk) return -1;
    return desc ? (bv as number) - (av as number) : (av as number) - (bv as number);
  };

  const strongBuyCount = recs?.strong_buys?.length ?? 0;
  const buyOnlyCount = recs?.buys?.length ?? 0;
  const strongSellCount = recs?.strong_sells?.length ?? 0;
  const sellOnlyCount = recs?.sells?.length ?? 0;

  const longRows = useMemo(() => {
    const q = query.trim().toUpperCase();
    const list =
      buySub === "strong_buy"
        ? [...(recs?.strong_buys || [])]
        : buySub === "buy"
          ? [...(recs?.buys || [])]
          : [...(recs?.strong_buys || []), ...(recs?.buys || [])];
    const filtered = q
      ? list.filter((p) => p.ticker.toUpperCase().includes(q) || (p.sector || "").toUpperCase().includes(q))
      : list;
    return filtered.sort((a, b) => {
      if (sortKey === "chg") return cmpNum(a.change_pct, b.change_pct, sortDesc);
      if (sortKey === "ml") return cmpNum(a.swing_forecast?.prob_up_10d, b.swing_forecast?.prob_up_10d, sortDesc);
      if (sortKey === "rr") return cmpNum(a.trade_plan?.rr_ratio, b.trade_plan?.rr_ratio, sortDesc);
      return cmpNum(a.score, b.score, sortDesc);
    });
  }, [recs, buySub, query, sortKey, sortDesc]);

  const shortRows = useMemo(() => {
    const q = query.trim().toUpperCase();
    const list =
      sellSub === "strong_sell"
        ? [...(recs?.strong_sells || [])]
        : sellSub === "sell"
          ? [...(recs?.sells || [])]
          : [...(recs?.strong_sells || []), ...(recs?.sells || [])];
    const filtered = q
      ? list.filter((p) => p.ticker.toUpperCase().includes(q) || (p.sector || "").toUpperCase().includes(q))
      : list;
    return filtered.sort((a, b) => {
      if (sortKey === "chg") return cmpNum(a.change_pct, b.change_pct, sortDesc);
      if (sortKey === "ml") return cmpNum(a.swing_forecast?.prob_up_10d, b.swing_forecast?.prob_up_10d, sortDesc);
      if (sortKey === "rr") return cmpNum(a.trade_plan?.rr_ratio, b.trade_plan?.rr_ratio, sortDesc);
      return cmpNum(Math.abs(a.score ?? 0), Math.abs(b.score ?? 0), sortDesc);
    });
  }, [recs, sellSub, query, sortKey, sortDesc]);

  const bottomRows = useMemo(() => {
    const q = query.trim().toUpperCase();
    const filtered = q
      ? bottoms.filter((b) => b.ticker.toUpperCase().includes(q) || (b.sector || "").toUpperCase().includes(q))
      : bottoms;
    return [...filtered].sort((a, b) => {
      if (sortKey === "rr") return cmpNum(a.trade_plan?.rr_ratio, b.trade_plan?.rr_ratio, sortDesc);
      if (sortKey === "chg") return cmpNum(a.chg_pct, b.chg_pct, sortDesc);
      return cmpNum(a.bottom_score, b.bottom_score, sortDesc);
    });
  }, [bottoms, query, sortKey, sortDesc]);

  const watchRows = useMemo(() => {
    const q = query.trim().toUpperCase();
    return q ? watchlist.filter((w) => w.ticker.toUpperCase().includes(q) || (w.name || "").toUpperCase().includes(q)) : watchlist;
  }, [watchlist, query]);

  const toggleSort = (k: typeof sortKey) => {
    if (sortKey === k) setSortDesc((v) => !v);
    else {
      setSortKey(k);
      setSortDesc(true);
    }
  };

  const handleAddWatch = async (e: React.FormEvent) => {
    e.preventDefault();
    const t = addTicker.trim().toUpperCase();
    if (!t) return;
    setAdding(true);
    try {
      await addToWatchlist(t);
      toast.success(`Added ${t} to watchlist`);
      setAddTicker("");
      onWatchlistChanged();
    } catch {
      toast.error(`Could not add ${t}`);
    } finally {
      setAdding(false);
    }
  };

  const handleRemoveWatch = async (ticker: string, e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await removeFromWatchlist(ticker);
      toast.success(`Removed ${ticker}`);
      onWatchlistChanged();
    } catch {
      toast.error(`Failed to remove ${ticker}`);
    }
  };

  const sortArrow = (k: typeof sortKey) =>
    sortKey === k ? (
      sortDesc ? <ArrowDown className="h-2.5 w-2.5 inline ml-0.5 text-primary" /> : <ArrowUp className="h-2.5 w-2.5 inline ml-0.5 text-primary" />
    ) : null;

  return (
    <div className="rounded-[8px] border border-border bg-card flex flex-col h-full overflow-hidden">
      {/* Mode Switcher Bar */}
      <div className="flex items-center justify-between gap-1 px-3 py-2 border-b border-border bg-background/35 overflow-x-auto">
        <div className="flex items-center gap-1 text-[12px] shrink-0">
          {(
            [
              ["desk", `DESK ${decisionBoard?.counts?.buy_now ?? 0}`, "text-accent-foreground"],
              ["long", `BUY ${strongBuyCount + buyOnlyCount}`, "text-emerald-500"],
              ["short", `SELL ${strongSellCount + sellOnlyCount}`, "text-rose-500"],
              ["bottoms", `BOTTOM ${bottomRows.length}`, "text-accent-foreground"],
              ["watchlist", `WATCH ${watchRows.length}`, "text-foreground"],
            ] as const
          ).map(([k, lbl, activeColor]) => (
            <button
              key={k}
              type="button"
              onClick={() => {
                setMode(k);
                if ((k === "bottoms" && sortKey === "ml") || ((k === "long" || k === "short") && sortKey === "rr")) {
                  setSortKey("score");
                  setSortDesc(true);
                }
              }}
              className={`px-2.5 py-1 rounded-[5px] transition-colors tabular-nums ${
                mode === k
                  ? `bg-accent font-semibold ${activeColor}`
                  : "text-muted-foreground hover:text-foreground hover:bg-secondary"
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      {/* Desk 4-Gate Sub-Pills */}
      {mode === "desk" && (
        <div className="px-3 py-1.5 border-b border-border bg-background/20 flex items-center gap-1.5 overflow-x-auto text-[11.5px] tabular-nums">
          {(
            [
              ["buy_now", `Buy Now ${decisionBoard?.counts?.buy_now ?? 0}`, "text-emerald-500"],
              ["holdings", `Held ${decisionBoard?.counts?.holdings_total ?? 0}`, "text-accent-foreground"],
              ["wait_dip", `Wait Dip ${decisionBoard?.counts?.wait_pullback ?? 0}`, "text-amber-500"],
              ["blocked", `Blocked ${(decisionBoard?.counts?.avoid_or_sell ?? 0) + (decisionBoard?.counts?.conflict ?? 0)}`, "text-rose-500"],
            ] as const
          ).map(([k, lbl, activeColor]) => (
            <button
              key={k}
              type="button"
              onClick={() => setDeskSub(k)}
              className={`px-2 py-0.5 rounded-[4px] whitespace-nowrap transition-colors ${
                deskSub === k
                  ? `bg-secondary font-semibold ${activeColor}`
                  : "text-muted-foreground hover:text-foreground hover:bg-secondary/50"
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      )}

      {/* 4-Level BUY Sub-Pills */}
      {mode === "long" && (
        <div className="px-3 py-1.5 border-b border-border bg-background/20 flex items-center gap-1.5 overflow-x-auto text-[11.5px] tabular-nums">
          {(
            [
              ["all", `All Buy ${strongBuyCount + buyOnlyCount}`, "text-emerald-400"],
              ["strong_buy", `Strong Buy ${strongBuyCount}`, "text-emerald-500"],
              ["buy", `Buy ${buyOnlyCount}`, "text-sky-400"],
            ] as const
          ).map(([k, lbl, activeColor]) => (
            <button
              key={k}
              type="button"
              onClick={() => setBuySub(k)}
              className={`px-2 py-0.5 rounded-[4px] whitespace-nowrap transition-colors ${
                buySub === k
                  ? `bg-secondary font-semibold ${activeColor}`
                  : "text-muted-foreground hover:text-foreground hover:bg-secondary/50"
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      )}

      {/* 4-Level SELL Sub-Pills */}
      {mode === "short" && (
        <div className="px-3 py-1.5 border-b border-border bg-background/20 flex items-center gap-1.5 overflow-x-auto text-[11.5px] tabular-nums">
          {(
            [
              ["all", `All Sell ${strongSellCount + sellOnlyCount}`, "text-rose-400"],
              ["strong_sell", `Strong Sell ${strongSellCount}`, "text-rose-500"],
              ["sell", `Sell ${sellOnlyCount}`, "text-amber-400"],
            ] as const
          ).map(([k, lbl, activeColor]) => (
            <button
              key={k}
              type="button"
              onClick={() => setSellSub(k)}
              className={`px-2 py-0.5 rounded-[4px] whitespace-nowrap transition-colors ${
                sellSub === k
                  ? `bg-secondary font-semibold ${activeColor}`
                  : "text-muted-foreground hover:text-foreground hover:bg-secondary/50"
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      )}

      {/* Filter / Add Strip */}
      <div className="px-3 py-2 border-b border-border flex items-center gap-2">
        <div className="relative flex-1">
          <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-2.5" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={mode === "watchlist" ? "Filter watchlist..." : "Filter ticker or sector..."}
            className="h-8 pl-8 text-[12.5px] bg-background"
          />
        </div>
        {mode === "watchlist" && (
          <form onSubmit={handleAddWatch} className="flex items-center gap-1.5">
            <Input
              value={addTicker}
              onChange={(e) => setAddTicker(e.target.value.toUpperCase())}
              placeholder="+ Symbol"
              className="h-8 w-28 text-[12.5px] bg-background"
              disabled={adding}
            />
            <Button type="submit" size="sm" variant="outline" className="h-8 w-8 p-0" disabled={adding}>
              <Plus className="h-3.5 w-3.5" />
            </Button>
          </form>
        )}
      </div>

      {/* Column Headers */}
      <div className="grid grid-cols-12 px-3 py-1.5 border-b border-border bg-background/40 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground select-none">
        {mode === "desk" ? (
          <>
            <div className="col-span-4">Symbol / Sector</div>
            <button type="button" className="col-span-3 text-right hover:text-foreground" onClick={() => toggleSort("chg")}>
              LTP / Chg{sortArrow("chg")}
            </button>
            <div className="col-span-2 text-center">Gates</div>
            <div className="col-span-3 text-right">Verdict</div>
          </>
        ) : mode === "bottoms" ? (
          <>
            <div className="col-span-4">Symbol</div>
            <div className="col-span-2 text-right">LTP</div>
            <div className="col-span-2 text-right">Floor</div>
            <button type="button" className="col-span-2 text-right hover:text-foreground" onClick={() => toggleSort("rr")}>
              R:R{sortArrow("rr")}
            </button>
            <button type="button" className="col-span-2 text-right hover:text-foreground" onClick={() => toggleSort("score")}>
              Scr{sortArrow("score")}
            </button>
          </>
        ) : mode === "watchlist" ? (
          <>
            <div className="col-span-3">Symbol</div>
            <div className="col-span-3 text-right">LTP / Chg</div>
            <div className="col-span-3 text-right">S1 / R1</div>
            <div className="col-span-3 text-right">OB Timing</div>
          </>
        ) : (
          <>
            <div className="col-span-4">Symbol / Sector</div>
            <button type="button" className="col-span-3 text-right hover:text-foreground" onClick={() => toggleSort("chg")}>
              LTP / Chg{sortArrow("chg")}
            </button>
            <button type="button" className="col-span-2 text-right hover:text-foreground" onClick={() => toggleSort("score")}>
              Scr{sortArrow("score")}
            </button>
            <button type="button" className="col-span-3 text-right hover:text-foreground" onClick={() => toggleSort("ml")}>
              10D / Flow{sortArrow("ml")}
            </button>
          </>
        )}
      </div>

      {/* Scrollable Matrix (matches left card height on lg+) */}
      <div className="flex-1 min-h-0 overflow-y-auto custom-scrollbar divide-y divide-border/60">
        {mode === "desk" && loadingDecision && !decisionBoard ? (
          <div className="p-2.5 space-y-2">
            {Array.from({ length: 10 }).map((_, i) => (
              <div key={i} className="h-11 rounded bg-secondary/50 animate-pulse" />
            ))}
          </div>
        ) : mode === "desk" ? (
          deskRows.length === 0 ? (
            <div className="py-12 text-center text-[13px] text-muted-foreground">
              No stocks match this Desk filter.
            </div>
          ) : (
            deskRows.map((d) => {
              const active = activeTicker === d.ticker.toUpperCase();
              const chg = d.change_pct ?? 0;
              return (
                <div
                  key={`${deskSub}-${d.ticker}`}
                  role="button"
                  tabIndex={0}
                  onClick={() => onSelectSymbol(decisionToMeta(d))}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") onSelectSymbol(decisionToMeta(d));
                  }}
                  className={`grid grid-cols-12 items-center px-3 py-2 cursor-pointer transition-colors tabular-nums ${
                    active ? "bg-accent border-l-2 border-l-primary" : "hover:bg-secondary/60 border-l-2 border-l-transparent"
                  }`}
                >
                  <div className="col-span-4 min-w-0 pr-2">
                    <div className="flex items-center gap-1.5">
                      <span className="text-[13px] font-semibold text-foreground truncate">{d.ticker}</span>
                      {d.holding && (
                        <span className="text-[9.5px] px-1 py-0.5 rounded bg-accent text-accent-foreground font-semibold shrink-0 leading-none">
                          {d.holding.holding_action}
                        </span>
                      )}
                    </div>
                    <div className="text-[11.5px] text-muted-foreground truncate mt-0.5">
                      {d.sector || "NSE"}
                      {d.trade_plan?.rr_ratio != null ? ` · 1:${d.trade_plan.rr_ratio.toFixed(1)}` : ""}
                    </div>
                  </div>
                  <div className="col-span-3 text-right">
                    <div className="text-[13px] font-semibold">
                      {Number.isFinite(d.price) ? `₹${d.price.toLocaleString("en-IN", { maximumFractionDigits: 1 })}` : "—"}
                    </div>
                    <div className={`text-[11.5px] ${chg >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                      {d.change_pct != null ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : "—"}
                    </div>
                  </div>
                  <div className="col-span-2 text-center">
                    <span className={`text-[12px] font-semibold ${d.gates_passed >= 4 ? "text-emerald-500" : d.gates_passed >= 3 ? "text-amber-500" : "text-rose-500"}`}>
                      {d.gates_passed}/{d.gates_total}
                    </span>
                    <div className="text-[10.5px] text-muted-foreground">
                      {d.bull_families}B/{d.bear_families}S
                    </div>
                  </div>
                  <div className="col-span-3 flex items-center justify-end gap-1.5">
                    <DecisionVerdictBadge action={d.action} label={d.action_label} className="text-[10px]" />
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectSymbol(decisionToMeta(d));
                        onOpenDecisionSheet(d);
                      }}
                      title={`Open 4-Gate Decision Sheet for ${d.ticker}`}
                      className="inline-flex items-center justify-center h-6 w-6 rounded-[4px] border border-border text-muted-foreground hover:text-foreground hover:bg-secondary shrink-0"
                    >
                      <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              );
            })
          )
        ) : (mode === "long" || mode === "short") && loadingRecs && !recs ? (
          <div className="p-2.5 space-y-2">
            {Array.from({ length: 10 }).map((_, i) => (
              <div key={i} className="h-11 rounded bg-secondary/50 animate-pulse" />
            ))}
          </div>
        ) : mode === "bottoms" && loadingBottoms && bottoms.length === 0 ? (
          <div className="p-2.5 space-y-2">
            {Array.from({ length: 10 }).map((_, i) => (
              <div key={i} className="h-11 rounded bg-secondary/50 animate-pulse" />
            ))}
          </div>
        ) : mode === "watchlist" && loadingWatch && watchlist.length === 0 ? (
          <div className="p-2.5 space-y-2">
            {Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="h-11 rounded bg-secondary/50 animate-pulse" />
            ))}
          </div>
        ) : mode === "bottoms" ? (
          bottomRows.length === 0 ? (
            <div className="py-12 text-center text-[13px] text-muted-foreground">
              No verified bottom-floor setups match filter.
            </div>
          ) : (
            bottomRows.map((b) => {
              const active = activeTicker === b.ticker.toUpperCase();
              return (
                <button
                  key={b.ticker}
                  type="button"
                  onClick={() => onSelectSymbol(bottomToMeta(b))}
                  className={`w-full grid grid-cols-12 items-center px-3 py-2 text-left transition-colors tabular-nums ${
                    active ? "bg-accent border-l-2 border-l-primary" : "hover:bg-secondary/60 border-l-2 border-l-transparent"
                  }`}
                >
                  <div className="col-span-4 min-w-0 pr-2">
                    <div className="flex items-center gap-1.5">
                      <span className="text-[13px] font-semibold text-foreground truncate">{b.ticker}</span>
                      {b.is_confirmed_bottom && (
                        <span className="text-[9.5px] px-1 py-0.5 rounded bg-emerald-500/15 text-emerald-500 font-semibold shrink-0 leading-none">
                          TURN
                        </span>
                      )}
                      {b.breakdown_risk?.grade === "WATCH" && (
                        <span className="text-[9.5px] px-1 py-0.5 rounded bg-amber-500/15 text-amber-500 font-semibold shrink-0 leading-none" title={`Knife risk ${b.breakdown_risk.score ?? 0}/100`}>
                          K{Math.round(b.breakdown_risk.score ?? 0)}
                        </span>
                      )}
                    </div>
                    <div className="text-[11.5px] text-muted-foreground truncate mt-0.5">
                      {Number.isFinite(b.range_pos_1y_pct) ? `${b.range_pos_1y_pct.toFixed(0)}% of 1Y` : "—"}
                      {b.turnaround?.confirm_count != null ? ` · ${b.turnaround.confirm_count}/5` : ""}
                    </div>
                  </div>
                  <div className="col-span-2 text-right">
                    <div className="text-[13px] font-semibold">
                      {Number.isFinite(b.price) ? `₹${b.price.toFixed(0)}` : "—"}
                    </div>
                    <div className={`text-[11.5px] ${(b.chg_pct ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                      {Number.isFinite(b.chg_pct) ? `${b.chg_pct >= 0 ? "+" : ""}${b.chg_pct.toFixed(1)}%` : "—"}
                    </div>
                  </div>
                  <div className="col-span-2 text-right">
                    <div className="text-[12.5px] font-medium text-emerald-500">
                      {b.bottom_support != null && Number.isFinite(b.bottom_support) ? `₹${b.bottom_support.toFixed(0)}` : "—"}
                    </div>
                    <div className="text-[11.5px] text-muted-foreground">
                      {b.dist_bottom_pct != null && Number.isFinite(b.dist_bottom_pct)
                        ? `${b.dist_bottom_pct >= 0 ? "+" : ""}${b.dist_bottom_pct.toFixed(1)}%`
                        : "—"}
                    </div>
                  </div>
                  <div className="col-span-2 text-right text-[12.5px] text-foreground">
                    {b.trade_plan?.rr_ratio != null ? `1:${b.trade_plan.rr_ratio.toFixed(1)}` : "—"}
                  </div>
                  <div className="col-span-2 text-right">
                    <Badge variant="outline" className="text-[11px] px-1.5 py-0 border-emerald-500/40 text-emerald-500">
                      {Math.round(b.bottom_score)}
                    </Badge>
                  </div>
                </button>
              );
            })
          )
        ) : mode === "watchlist" ? (
          watchRows.length === 0 ? (
            <div className="py-12 text-center text-[13px] text-muted-foreground">
              Watchlist empty. Add a symbol above.
            </div>
          ) : (
            watchRows.map((w) => {
              const active = activeTicker === w.ticker.toUpperCase();
              const chg = w.change_percent ?? 0;
              const verdict = w.entry_timing?.verdict || "NEUTRAL";
              const timingCls =
                verdict === "BUY_NOW"
                  ? "border-emerald-500/45 bg-emerald-500/10 text-emerald-500"
                  : verdict === "WAIT_PULLBACK"
                    ? "border-amber-500/45 bg-amber-500/10 text-amber-500"
                    : verdict === "AVOID_BEARISH"
                      ? "border-rose-500/45 bg-rose-500/10 text-rose-500"
                      : "border-border text-muted-foreground";
              return (
                <div
                  key={w.ticker}
                  role="button"
                  tabIndex={0}
                  onClick={() => onSelectSymbol(watchToMeta(w))}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") onSelectSymbol(watchToMeta(w));
                  }}
                  className={`grid grid-cols-12 items-center px-3 py-2 cursor-pointer transition-colors tabular-nums ${
                    active ? "bg-accent border-l-2 border-l-primary" : "hover:bg-secondary/60 border-l-2 border-l-transparent"
                  }`}
                >
                  <div className="col-span-3 min-w-0 flex items-center gap-1.5">
                    <span className="text-[13px] font-semibold text-foreground truncate">{w.ticker}</span>
                  </div>
                  <div className="col-span-3 text-right">
                    <div className="text-[13px] font-semibold">
                      {w.price != null ? `₹${w.price.toFixed(1)}` : "—"}
                    </div>
                    <div className={`text-[11.5px] ${chg >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                      {w.change_percent != null ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : "—"}
                    </div>
                  </div>
                  <div className="col-span-3 text-right text-[11.5px]">
                    <div className="text-emerald-500">
                      S {w.support?.level != null ? w.support.level.toFixed(0) : "—"}
                    </div>
                    <div className="text-rose-400">
                      R {w.resistance?.level != null ? w.resistance.level.toFixed(0) : "—"}
                    </div>
                  </div>
                  <div className="col-span-3 flex items-center justify-end gap-1.5">
                    <Badge variant="outline" className={`text-[10px] px-1.5 py-0 ${timingCls}`}>
                      {verdict === "BUY_NOW" ? "BUY" : verdict === "WAIT_PULLBACK" ? "WAIT" : verdict === "AVOID_BEARISH" ? "AVOID" : "—"}
                    </Badge>
                    <button
                      type="button"
                      onClick={(e) => void handleRemoveWatch(w.ticker, e)}
                      className="text-muted-foreground/70 hover:text-rose-500 p-0.5"
                      title={`Remove ${w.ticker}`}
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              );
            })
          )
        ) : (
          (mode === "long" ? longRows : shortRows).map((p) => {
            const active = activeTicker === p.ticker.toUpperCase();
            const isLong = mode === "long";
            const chg = p.change_pct ?? 0;
            const ml10 = p.swing_forecast?.prob_up_10d;
            const flowAgree = p.flow_confluence?.agree;
            const flowTot = p.flow_confluence?.total_checks;
            return (
              <button
                key={p.ticker}
                type="button"
                onClick={() => onSelectSymbol(pickToMeta(p))}
                className={`w-full grid grid-cols-12 items-center px-3 py-2 text-left transition-colors tabular-nums ${
                  active ? "bg-accent border-l-2 border-l-primary" : "hover:bg-secondary/60 border-l-2 border-l-transparent"
                }`}
              >
                <div className="col-span-4 min-w-0 pr-2">
                  <div className="flex items-center gap-1.5">
                    <span className="text-[13px] font-semibold text-foreground truncate">{p.ticker}</span>
                    {watchSet.has(p.ticker.toUpperCase()) && (
                      <span className="h-1.5 w-1.5 rounded-full bg-amber-400 shrink-0" title="In watchlist" />
                    )}
                    {isLong && p.entry_timing === "BOTTOM_CONFIRMED" && (
                      <span className="text-[9.5px] px-1 py-0.5 rounded bg-emerald-500/15 text-emerald-500 font-semibold shrink-0 leading-none">
                        BTM
                      </span>
                    )}
                    {isLong && p.entry_timing === "PULLBACK_BUY" && (
                      <span
                        className="text-[9.5px] px-1 py-0.5 rounded bg-sky-500/15 text-accent-foreground font-semibold shrink-0 leading-none"
                        title="Pullback Buy entry timing"
                      >
                        DIP
                      </span>
                    )}
                    {p.playbook_consensus && (p.playbook_consensus.votes ?? 0) === 3 && (
                      <span
                        className="text-[9px] px-1 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 font-semibold shrink-0 leading-none"
                        title={p.playbook_consensus.headline || "Quant Playbook Sweet Spot (3/9)"}
                      >
                        PB 3/9★
                      </span>
                    )}
                    {p.playbook_consensus && ((p.playbook_consensus.votes ?? 0) === 4 || (p.playbook_consensus.votes ?? 0) === 2) && (
                      <span
                        className="text-[9px] px-1 py-0.5 rounded bg-sky-500/15 text-sky-300 font-semibold shrink-0 leading-none"
                        title={p.playbook_consensus.headline || "Quant Playbook Consensus"}
                      >
                        PB {p.playbook_consensus.votes}/9
                      </span>
                    )}
                    {p.playbook_consensus?.crowded && (
                      <span
                        className="text-[9px] px-1 py-0.5 rounded bg-amber-500/20 text-amber-300 font-semibold shrink-0 leading-none"
                        title={p.playbook_consensus.headline || "Crowded 5+/9 — avoid chasing"}
                      >
                        PB 5+!
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-muted-foreground truncate mt-0.5" title={formatPickStrategies(p)}>
                    <span className={p.playbook_consensus?.voters?.length ? "text-emerald-400/90 font-medium" : ""}>
                      {formatPickStrategies(p)}
                    </span>
                    {p.sector ? <span className="text-muted-foreground/70"> · {p.sector}</span> : null}
                    {p.breakdown_risk?.score != null && p.breakdown_risk.score >= 30 ? ` · K${Math.round(p.breakdown_risk.score)}` : ""}
                  </div>
                </div>
                <div className="col-span-3 text-right">
                  <div className="text-[13px] font-semibold">
                    {Number.isFinite(p.price) ? `₹${p.price.toLocaleString("en-IN", { maximumFractionDigits: 1 })}` : "—"}
                  </div>
                  <div className={`text-[11.5px] ${chg >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                    {Number.isFinite(chg) ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : "—"}
                  </div>
                </div>
                <div className="col-span-2 text-right">
                  <span
                    className={`text-[13px] font-semibold ${
                      isLong ? "text-emerald-500" : "text-rose-500"
                    }`}
                  >
                    {Number.isFinite(p.score) ? `${p.score >= 0 ? "+" : ""}${p.score.toFixed(1)}` : "—"}
                  </span>
                  <div className="text-[11px] text-muted-foreground">
                    RSI {p.rsi != null ? Math.round(p.rsi) : "—"}
                  </div>
                </div>
                <div className="col-span-3 text-right">
                  <div className={`text-[12px] font-semibold ${ml10 != null ? (ml10 >= 55 ? "text-emerald-500" : ml10 <= 45 ? "text-rose-500" : "text-muted-foreground") : "text-muted-foreground"}`}>
                    {ml10 != null ? `${ml10}% UP` : "—"}
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    {flowTot ? `${flowAgree}/${flowTot} ${p.flow_confluence?.side === "BULL" ? "B" : p.flow_confluence?.side === "BEAR" ? "S" : "N"}` : "—"}
                  </div>
                </div>
              </button>
            );
          })
        )}
      </div>
    </div>
  );
}
