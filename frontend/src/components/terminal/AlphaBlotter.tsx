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
import { ArrowDown, ArrowUp, Plus, Search, X } from "lucide-react";
import { toast } from "sonner";

type BlotterMode = "long" | "short" | "bottoms" | "watchlist";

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
  recs,
  bottoms,
  watchlist,
  loadingRecs,
  loadingBottoms,
  loadingWatch,
  activeTicker,
  onSelectSymbol,
  onWatchlistChanged,
}: {
  recs: TerminalRecommendations | null;
  bottoms: TerminalBottomItem[];
  watchlist: WatchlistItem[];
  loadingRecs: boolean;
  loadingBottoms: boolean;
  loadingWatch: boolean;
  activeTicker: string;
  onSelectSymbol: (meta: SelectedSymbolMeta) => void;
  onWatchlistChanged: () => void;
}) {
  const [mode, setMode] = useState<BlotterMode>("long");
  const [query, setQuery] = useState("");
  const [sortKey, setSortKey] = useState<"score" | "chg" | "ml" | "rr">("score");
  const [sortDesc, setSortDesc] = useState(true);
  const [addTicker, setAddTicker] = useState("");
  const [adding, setAdding] = useState(false);

  const watchSet = useMemo(() => new Set(watchlist.map((w) => w.ticker.toUpperCase())), [watchlist]);

  const cmpNum = (av: number | null | undefined, bv: number | null | undefined, desc: boolean) => {
    const aOk = av != null && Number.isFinite(av);
    const bOk = bv != null && Number.isFinite(bv);
    if (!aOk && !bOk) return 0;
    if (!aOk) return 1;
    if (!bOk) return -1;
    return desc ? (bv as number) - (av as number) : (av as number) - (bv as number);
  };

  const longRows = useMemo(() => {
    const q = query.trim().toUpperCase();
    const list = [...(recs?.strong_buys || []), ...(recs?.buys || [])];
    const filtered = q
      ? list.filter((p) => p.ticker.toUpperCase().includes(q) || (p.sector || "").toUpperCase().includes(q))
      : list;
    return filtered.sort((a, b) => {
      if (sortKey === "chg") return cmpNum(a.change_pct, b.change_pct, sortDesc);
      if (sortKey === "ml") return cmpNum(a.swing_forecast?.prob_up_10d, b.swing_forecast?.prob_up_10d, sortDesc);
      if (sortKey === "rr") return cmpNum(a.trade_plan?.rr_ratio, b.trade_plan?.rr_ratio, sortDesc);
      return cmpNum(a.score, b.score, sortDesc);
    });
  }, [recs, query, sortKey, sortDesc]);

  const shortRows = useMemo(() => {
    const q = query.trim().toUpperCase();
    const list = [...(recs?.strong_sells || []), ...(recs?.sells || [])];
    const filtered = q
      ? list.filter((p) => p.ticker.toUpperCase().includes(q) || (p.sector || "").toUpperCase().includes(q))
      : list;
    return filtered.sort((a, b) => {
      if (sortKey === "chg") return cmpNum(a.change_pct, b.change_pct, sortDesc);
      if (sortKey === "ml") return cmpNum(a.swing_forecast?.prob_up_10d, b.swing_forecast?.prob_up_10d, sortDesc);
      if (sortKey === "rr") return cmpNum(a.trade_plan?.rr_ratio, b.trade_plan?.rr_ratio, sortDesc);
      return cmpNum(Math.abs(a.score ?? 0), Math.abs(b.score ?? 0), sortDesc);
    });
  }, [recs, query, sortKey, sortDesc]);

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
    <div className="rounded-lg border border-border/80 bg-card/95 flex flex-col h-[568px] overflow-hidden">
      {/* Mode Switcher Bar */}
      <div className="flex items-center justify-between gap-1 px-2 py-1.5 border-b border-border/70 bg-muted/25 overflow-x-auto">
        <div className="flex items-center gap-0.5 font-mono text-[11px] shrink-0">
          {(
            [
              ["long", `LONG ${longRows.length}`, "text-emerald-500"],
              ["short", `SHORT ${shortRows.length}`, "text-rose-500"],
              ["bottoms", `BOTTOM ${bottomRows.length}`, "text-sky-400"],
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
              className={`px-2 py-1 rounded transition-colors ${
                mode === k
                  ? `bg-background border border-border font-bold shadow-xs ${activeColor}`
                  : "text-muted-foreground hover:text-foreground border border-transparent"
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      {/* Filter / Add Strip */}
      <div className="px-2 py-1.5 border-b border-border/60 flex items-center gap-1.5">
        <div className="relative flex-1">
          <Search className="h-3 w-3 text-muted-foreground absolute left-2 top-2" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={mode === "watchlist" ? "Filter watchlist..." : "Filter ticker or sector..."}
            className="h-7 pl-6 text-[11px] font-mono bg-background/60"
          />
        </div>
        {mode === "watchlist" && (
          <form onSubmit={handleAddWatch} className="flex items-center gap-1">
            <Input
              value={addTicker}
              onChange={(e) => setAddTicker(e.target.value.toUpperCase())}
              placeholder="+ Symbol"
              className="h-7 w-24 text-[11px] font-mono bg-background/60"
              disabled={adding}
            />
            <Button type="submit" size="sm" variant="outline" className="h-7 w-7 p-0" disabled={adding}>
              <Plus className="h-3 w-3" />
            </Button>
          </form>
        )}
      </div>

      {/* Column Headers */}
      <div className="grid grid-cols-12 px-2.5 py-1 border-b border-border/60 bg-muted/15 text-[10px] font-mono uppercase tracking-wider text-muted-foreground select-none">
        {mode === "bottoms" ? (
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

      {/* Dense Scrollable Matrix */}
      <div className="flex-1 overflow-y-auto custom-scrollbar divide-y divide-border/40">
        {(mode === "long" || mode === "short") && loadingRecs && !recs ? (
          <div className="p-2 space-y-1.5">
            {Array.from({ length: 12 }).map((_, i) => (
              <div key={i} className="h-9 rounded bg-muted/30 animate-pulse" />
            ))}
          </div>
        ) : mode === "bottoms" && loadingBottoms && bottoms.length === 0 ? (
          <div className="p-2 space-y-1.5">
            {Array.from({ length: 10 }).map((_, i) => (
              <div key={i} className="h-9 rounded bg-muted/30 animate-pulse" />
            ))}
          </div>
        ) : mode === "watchlist" && loadingWatch && watchlist.length === 0 ? (
          <div className="p-2 space-y-1.5">
            {Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="h-9 rounded bg-muted/30 animate-pulse" />
            ))}
          </div>
        ) : mode === "bottoms" ? (
          bottomRows.length === 0 ? (
            <div className="py-12 text-center text-xs text-muted-foreground font-mono">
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
                  className={`w-full grid grid-cols-12 items-center px-2.5 py-1.5 text-left transition-colors font-mono tabular-nums ${
                    active ? "bg-primary/12 border-l-2 border-l-primary" : "hover:bg-muted/40 border-l-2 border-l-transparent"
                  }`}
                >
                  <div className="col-span-4 min-w-0">
                    <div className="flex items-center gap-1">
                      <span className="text-xs font-bold text-foreground truncate">{b.ticker}</span>
                      {b.is_confirmed_bottom && (
                        <span className="text-[8px] px-1 rounded-sm bg-emerald-500/15 border border-emerald-500/40 text-emerald-500 font-bold shrink-0">
                          TURN
                        </span>
                      )}
                      {b.breakdown_risk?.grade === "WATCH" && (
                        <span className="text-[8px] px-1 rounded-sm bg-amber-500/15 border border-amber-500/40 text-amber-500 font-bold shrink-0" title={`Knife risk ${b.breakdown_risk.score ?? 0}/100`}>
                          K{Math.round(b.breakdown_risk.score ?? 0)}
                        </span>
                      )}
                    </div>
                    <div className="text-[10px] text-muted-foreground truncate">
                      {Number.isFinite(b.range_pos_1y_pct) ? `${b.range_pos_1y_pct.toFixed(0)}% of 1Y` : "—"}
                      {b.turnaround?.confirm_count != null ? ` · ${b.turnaround.confirm_count}/5` : ""}
                    </div>
                  </div>
                  <div className="col-span-2 text-right">
                    <div className="text-xs font-semibold">
                      {Number.isFinite(b.price) ? `₹${b.price.toFixed(0)}` : "—"}
                    </div>
                    <div className={`text-[10px] ${(b.chg_pct ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                      {Number.isFinite(b.chg_pct) ? `${b.chg_pct >= 0 ? "+" : ""}${b.chg_pct.toFixed(1)}%` : "—"}
                    </div>
                  </div>
                  <div className="col-span-2 text-right">
                    <div className="text-[11px] text-emerald-500">
                      {b.bottom_support != null && Number.isFinite(b.bottom_support) ? `₹${b.bottom_support.toFixed(0)}` : "—"}
                    </div>
                    <div className="text-[10px] text-muted-foreground">
                      {b.dist_bottom_pct != null && Number.isFinite(b.dist_bottom_pct)
                        ? `${b.dist_bottom_pct >= 0 ? "+" : ""}${b.dist_bottom_pct.toFixed(1)}%`
                        : "—"}
                    </div>
                  </div>
                  <div className="col-span-2 text-right text-[11px] text-foreground">
                    {b.trade_plan?.rr_ratio != null ? `1:${b.trade_plan.rr_ratio.toFixed(1)}` : "—"}
                  </div>
                  <div className="col-span-2 text-right">
                    <Badge variant="outline" className="text-[10px] px-1.5 py-0 border-emerald-500/40 text-emerald-500">
                      {Math.round(b.bottom_score)}
                    </Badge>
                  </div>
                </button>
              );
            })
          )
        ) : mode === "watchlist" ? (
          watchRows.length === 0 ? (
            <div className="py-12 text-center text-xs text-muted-foreground font-mono">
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
                  className={`grid grid-cols-12 items-center px-2.5 py-1.5 cursor-pointer transition-colors font-mono tabular-nums ${
                    active ? "bg-primary/12 border-l-2 border-l-primary" : "hover:bg-muted/40 border-l-2 border-l-transparent"
                  }`}
                >
                  <div className="col-span-3 min-w-0 flex items-center gap-1">
                    <span className="text-xs font-bold text-foreground truncate">{w.ticker}</span>
                  </div>
                  <div className="col-span-3 text-right">
                    <div className="text-xs font-semibold">
                      {w.price != null ? `₹${w.price.toFixed(1)}` : "—"}
                    </div>
                    <div className={`text-[10px] ${chg >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                      {w.change_percent != null ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : "—"}
                    </div>
                  </div>
                  <div className="col-span-3 text-right text-[10px]">
                    <div className="text-emerald-500/90">
                      S {w.support?.level != null ? w.support.level.toFixed(0) : "—"}
                    </div>
                    <div className="text-rose-400/90">
                      R {w.resistance?.level != null ? w.resistance.level.toFixed(0) : "—"}
                    </div>
                  </div>
                  <div className="col-span-3 flex items-center justify-end gap-1">
                    <Badge variant="outline" className={`text-[9px] px-1 py-0 ${timingCls}`}>
                      {verdict === "BUY_NOW" ? "BUY" : verdict === "WAIT_PULLBACK" ? "WAIT" : verdict === "AVOID_BEARISH" ? "AVOID" : "—"}
                    </Badge>
                    <button
                      type="button"
                      onClick={(e) => void handleRemoveWatch(w.ticker, e)}
                      className="text-muted-foreground/60 hover:text-rose-500 p-0.5"
                      title={`Remove ${w.ticker}`}
                    >
                      <X className="h-3 w-3" />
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
                className={`w-full grid grid-cols-12 items-center px-2.5 py-1.5 text-left transition-colors font-mono tabular-nums ${
                  active ? "bg-primary/12 border-l-2 border-l-primary" : "hover:bg-muted/40 border-l-2 border-l-transparent"
                }`}
              >
                <div className="col-span-4 min-w-0">
                  <div className="flex items-center gap-1">
                    <span className="text-xs font-bold text-foreground truncate">{p.ticker}</span>
                    {watchSet.has(p.ticker.toUpperCase()) && (
                      <span className="h-1.5 w-1.5 rounded-full bg-amber-400 shrink-0" title="In watchlist" />
                    )}
                    {isLong && p.entry_timing === "BOTTOM_CONFIRMED" && (
                      <span className="text-[8px] px-1 rounded-sm bg-emerald-500/15 border border-emerald-500/40 text-emerald-500 font-bold shrink-0">
                        BTM
                      </span>
                    )}
                    {isLong && p.entry_timing === "PULLBACK_BUY" && (
                      <span className="text-[8px] px-1 rounded-sm bg-sky-500/15 border border-sky-500/40 text-sky-400 font-bold shrink-0">
                        PB
                      </span>
                    )}
                  </div>
                  <div className="text-[10px] text-muted-foreground truncate">
                    {p.sector || p.setup_type || "NSE"}
                    {p.breakdown_risk?.score != null && p.breakdown_risk.score >= 30 ? ` · K${Math.round(p.breakdown_risk.score)}` : ""}
                  </div>
                </div>
                <div className="col-span-3 text-right">
                  <div className="text-xs font-semibold">
                    {Number.isFinite(p.price) ? `₹${p.price.toLocaleString("en-IN", { maximumFractionDigits: 1 })}` : "—"}
                  </div>
                  <div className={`text-[10px] ${chg >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                    {Number.isFinite(chg) ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : "—"}
                  </div>
                </div>
                <div className="col-span-2 text-right">
                  <span
                    className={`text-xs font-bold ${
                      isLong ? "text-emerald-500" : "text-rose-500"
                    }`}
                  >
                    {Number.isFinite(p.score) ? `${p.score >= 0 ? "+" : ""}${p.score.toFixed(1)}` : "—"}
                  </span>
                  <div className="text-[9px] text-muted-foreground">
                    R {p.rsi != null ? Math.round(p.rsi) : "—"}
                  </div>
                </div>
                <div className="col-span-3 text-right">
                  <div className={`text-[10px] font-semibold ${ml10 != null ? (ml10 >= 55 ? "text-emerald-500" : ml10 <= 45 ? "text-rose-500" : "text-muted-foreground") : "text-muted-foreground"}`}>
                    {ml10 != null ? `${ml10}% UP` : "—"}
                  </div>
                  <div className="text-[10px] text-muted-foreground">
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
