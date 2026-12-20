"use client";

import { useEffect, useRef, useState } from "react";
import { getWatchlist, getMarketStatus, addToWatchlist, removeFromWatchlist } from "@/lib/api";
import type { WatchlistItem } from "@/lib/types";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Plus, X, TrendingUp, TrendingDown, CheckCircle2, Clock, ShieldAlert, Layers } from "lucide-react";
import { toast } from "sonner";
import Link from "next/link";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { formatISTTime } from "@/lib/utils";

function fmtPrice(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toLocaleString("en-IN", { maximumFractionDigits: 2 });
}

function getTimingBadge(item: WatchlistItem) {
  const et = item.entry_timing;
  if (!et) {
    return { text: "—", cls: "border-border text-muted-foreground bg-muted/40" };
  }
  if (et.verdict === "BUY_NOW") {
    return {
      text: "BUY NOW",
      cls: "border-emerald-500/45 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
    };
  }
  if (et.verdict === "WAIT_PULLBACK") {
    return {
      text: "WAIT OB",
      cls: "border-amber-500/45 bg-amber-500/15 text-amber-700 dark:text-amber-300",
    };
  }
  if (et.verdict === "AVOID_BEARISH") {
    return {
      text: "AVOID",
      cls: "border-rose-500/45 bg-rose-500/15 text-rose-700 dark:text-rose-300",
    };
  }
  return {
    text: "WATCH",
    cls: "border-border bg-muted/40 text-muted-foreground",
  };
}

export function Watchlist() {
  const [items, setItems] = useState<WatchlistItem[]>([]);
  const [newTicker, setNewTicker] = useState("");
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [isMarketOpen, setIsMarketOpen] = useState(false);
  const [pollMs, setPollMs] = useState<number | null>(null);
  const [lastSyncedAt, setLastSyncedAt] = useState<Date | null>(null);
  const [hovered, setHovered] = useState<{
    item: WatchlistItem;
    top: number;
    left: number;
  } | null>(null);
  const hoverCloseTimer = useRef<number | null>(null);
  const marketOpenRef = useRef(false);

  // Fetches the list; callers that need the spinner set `loading` first.
  const fetchItems = (opts?: { live?: boolean; quiet?: boolean }) => {
    setErrorMsg(null);
    getWatchlist(Boolean(opts?.live))
      .then((data) => {
        setItems(data as WatchlistItem[]);
        setLastSyncedAt(new Date());
      })
      .catch((err) => {
        const msg = err instanceof Error ? err.message : "Failed to load watchlist";
        setErrorMsg(msg);
        if (!opts?.quiet) toast.error(msg);
      })
      .finally(() => setLoading(false));
  };

  const refresh = () => {
    setLoading(true);
    fetchItems({ live: true });
  };

  useEffect(() => {
    fetchItems({ live: false });
    let cancelled = false;

    getMarketStatus()
      .then((ms) => {
        if (cancelled) return;
        const m = ms as { is_open?: boolean; session?: string };
        const openNow = Boolean(m?.is_open || m?.session === "open" || m?.session === "closing_hour" || m?.session === "pre_market");
        marketOpenRef.current = openNow;
        setIsMarketOpen(openNow);
        setPollMs(openNow ? 20_000 : 60_000);
      })
      .catch(() => {
        if (!cancelled) setPollMs(60_000);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  useVisibleInterval(() => {
    fetchItems({ live: marketOpenRef.current, quiet: true });
  }, pollMs);

  const handleAdd = async () => {
    if (!newTicker.trim()) return;
    try {
      await addToWatchlist(newTicker.trim());
      setNewTicker("");
      refresh();
      toast.success(`Added ${newTicker.toUpperCase()} to watchlist`);
    } catch {
      toast.error("Failed to add ticker");
    }
  };

  const handleRemove = async (ticker: string) => {
    try {
      await removeFromWatchlist(ticker);
      if (hovered?.item.ticker === ticker) setHovered(null);
      refresh();
    } catch {
      toast.error("Failed to remove ticker");
    }
  };

  const openHoverCard = (item: WatchlistItem, targetEl: HTMLElement) => {
    if (hoverCloseTimer.current !== null) {
      window.clearTimeout(hoverCloseTimer.current);
      hoverCloseTimer.current = null;
    }
    const rect = targetEl.getBoundingClientRect();
    const cardW = 340;
    const cardH = 330;
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    // Place to the left of the right-rail Watchlist if room, otherwise below/above within viewport
    let left = rect.left - cardW - 10;
    if (left < 12) {
      left = Math.min(vw - cardW - 12, Math.max(12, rect.left));
    }
    let top = rect.top - 12;
    if (top + cardH > vh - 12) {
      top = Math.max(12, vh - cardH - 12);
    }
    setHovered({ item, top, left });
  };

  const scheduleCloseHover = () => {
    if (hoverCloseTimer.current !== null) {
      window.clearTimeout(hoverCloseTimer.current);
    }
    hoverCloseTimer.current = window.setTimeout(() => {
      setHovered(null);
    }, 150);
  };

  const cancelCloseHover = () => {
    if (hoverCloseTimer.current !== null) {
      window.clearTimeout(hoverCloseTimer.current);
      hoverCloseTimer.current = null;
    }
  };

  return (
    <>
      <Card className="py-0 gap-1.5">
        <CardHeader className="px-3 pt-2.5 pb-1">
          <div className="flex items-center justify-between gap-2">
            <div>
              <CardTitle className="text-base">Watchlist</CardTitle>
              <p className="text-[10px] text-muted-foreground">
                Hover any symbol for OB entry timing, Supp/Res &amp; seasonality
              </p>
            </div>
            <span className="inline-flex items-center gap-1 text-[10px] text-muted-foreground tabular-nums shrink-0">
              <span
                className={`h-1.5 w-1.5 rounded-full ${isMarketOpen ? "bg-emerald-500 animate-pulse" : "bg-muted-foreground/50"}`}
              />
              {isMarketOpen ? "LIVE 15s" : "AUTO 60s"}
              {lastSyncedAt ? ` · ${formatISTTime(lastSyncedAt)}` : ""}
            </span>
          </div>
          <div className="flex gap-1.5 mt-1">
            <Input
              placeholder="Add ticker (e.g., RELIANCE)"
              value={newTicker}
              onChange={(e) => setNewTicker(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleAdd()}
              className="h-7 text-xs"
            />
            <Button size="sm" onClick={handleAdd} className="h-7 px-2.5" aria-label="Add ticker to watchlist">
              <Plus className="h-3 w-3" />
            </Button>
          </div>
        </CardHeader>
        <CardContent className="px-3 pb-2.5 pt-0">
          {loading ? (
            <div className="space-y-2">
              {[1, 2, 3].map((i) => (
                <div key={i} className="h-10 bg-muted rounded animate-pulse" />
              ))}
            </div>
          ) : errorMsg && items.length === 0 ? (
            <div className="py-4 text-center space-y-2">
              <p className="text-xs text-rose-500">{errorMsg}</p>
              <Button size="sm" variant="outline" className="h-7 text-xs" onClick={refresh}>
                Retry Watchlist
              </Button>
            </div>
          ) : items.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              No tickers in watchlist. Add one above.
            </p>
          ) : (
            <div className="divide-y divide-border/60">
              {items.map((item) => {
                const badge = getTimingBadge(item);
                const seas = item.seasonality;
                const sup = item.support;
                const res = item.resistance;
                const isActiveHover = hovered?.item.ticker === item.ticker;

                return (
                  <div
                    key={item.ticker}
                    onMouseEnter={(e) => openHoverCard(item, e.currentTarget)}
                    onMouseLeave={scheduleCloseHover}
                    onFocus={(e) => openHoverCard(item, e.currentTarget)}
                    onBlur={scheduleCloseHover}
                    className={`group relative py-1.5 px-1.5 -mx-1.5 rounded-md transition-colors ${
                      isActiveHover ? "bg-muted/70" : "hover:bg-muted/45"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      {/* Left: Ticker + OB Entry Pill */}
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <Link
                            href={`/analysis?ticker=${encodeURIComponent(item.ticker)}`}
                            className="font-semibold text-xs sm:text-sm hover:underline"
                          >
                            {item.ticker}
                          </Link>
                          <span
                            className={`inline-flex items-center rounded border px-1.5 py-[1px] text-[9px] font-bold tracking-wide leading-tight ${badge.cls}`}
                          >
                            {badge.text}
                          </span>
                          {seas && (
                            <span
                              className={`text-[10px] font-mono tabular-nums ${
                                seas.avg_return_pct >= 1
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : seas.avg_return_pct <= -1
                                    ? "text-rose-600 dark:text-rose-400"
                                    : "text-muted-foreground"
                              }`}
                              title={`${seas.month_name} historical avg (${seas.sample_years}y, ${seas.win_rate}% win rate)`}
                            >
                              {seas.short_name} {seas.avg_return_pct >= 0 ? "+" : ""}
                              {seas.avg_return_pct.toFixed(1)}% ({Math.round(seas.win_rate)}%)
                            </span>
                          )}
                        </div>

                        {/* Supp & Res compact strip */}
                        <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[10px] font-mono tabular-nums text-muted-foreground">
                          <span>
                            <span className="text-emerald-600 dark:text-emerald-400 font-semibold">S:</span>{" "}
                            {sup ? `₹${fmtPrice(sup.level)}` : "—"}
                          </span>
                          <span>
                            <span className="text-rose-600 dark:text-rose-400 font-semibold">R:</span>{" "}
                            {res ? `₹${fmtPrice(res.level)}` : "—"}
                          </span>
                          {item.order_block && (
                            <span className="truncate text-[9.5px]">
                              OB {item.order_block.side} {item.order_block.status === "IN_ZONE" ? "IN" : `Q${item.order_block.quality}`}
                            </span>
                          )}
                        </div>
                      </div>

                      {/* Right: Price + Change % + Remove */}
                      <div className="flex items-center gap-1 shrink-0">
                        <div className="text-right tabular-nums">
                          <div className="text-xs sm:text-sm font-medium">
                            {item.price != null ? `₹${fmtPrice(item.price)}` : "-"}
                          </div>
                          {item.change_percent != null ? (
                            <div
                              className={`text-[11px] flex items-center justify-end gap-0.5 ${
                                item.change_percent >= 0
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : "text-rose-600 dark:text-rose-400"
                              }`}
                            >
                              {item.change_percent >= 0 ? (
                                <TrendingUp className="h-2.5 w-2.5" />
                              ) : (
                                <TrendingDown className="h-2.5 w-2.5" />
                              )}
                              {item.change_percent >= 0 ? "+" : ""}
                              {item.change_percent.toFixed(2)}%
                            </div>
                          ) : (
                            <div className="text-[11px] text-muted-foreground">-</div>
                          )}
                        </div>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 w-6 p-0 opacity-60 hover:opacity-100"
                          onClick={() => handleRemove(item.ticker)}
                          aria-label={`Remove ${item.ticker} from watchlist`}
                        >
                          <X className="h-3 w-3" />
                        </Button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Mouse-Hover Watchlist Intelligence & OB Entry Timing Popover */}
      {hovered && (
        <div
          onMouseEnter={cancelCloseHover}
          onMouseLeave={scheduleCloseHover}
          style={{ top: hovered.top, left: hovered.left, width: 340 }}
          className="fixed z-50 rounded-xl border border-border bg-popover/98 text-popover-foreground shadow-2xl backdrop-blur-md p-3 space-y-2.5 text-xs"
        >
          {(() => {
            const it = hovered.item;
            const et = it.entry_timing;
            const ob = it.order_block;
            const sup = it.support;
            const res = it.resistance;
            const seas = it.seasonality;
            const badge = getTimingBadge(it);

            return (
              <>
                <div className="flex items-start justify-between gap-2 border-b border-border pb-2">
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="font-bold text-sm">{it.ticker}</span>
                      <Badge variant="outline" className={`text-[10px] px-1.5 py-0 ${badge.cls}`}>
                        {et?.label || "Watch"}
                      </Badge>
                    </div>
                    <div className="text-[10px] text-muted-foreground truncate">{it.name}</div>
                  </div>
                  <div className="text-right font-mono tabular-nums shrink-0">
                    <div className="font-bold text-sm">
                      {it.price != null ? `₹${fmtPrice(it.price)}` : "—"}
                    </div>
                    {it.change_percent != null && (
                      <div
                        className={`text-[10px] font-semibold ${
                          it.change_percent >= 0 ? "text-emerald-500" : "text-rose-500"
                        }`}
                      >
                        {it.change_percent >= 0 ? "+" : ""}
                        {it.change_percent.toFixed(2)}%
                      </div>
                    )}
                  </div>
                </div>

                {/* Right Time to Buy Verdict Callout */}
                {et && (
                  <div
                    className={`rounded-lg border px-2.5 py-2 space-y-1 ${
                      et.can_buy_now
                        ? "border-emerald-500/40 bg-emerald-500/10"
                        : et.verdict === "WAIT_PULLBACK"
                          ? "border-amber-500/40 bg-amber-500/10"
                          : et.verdict === "AVOID_BEARISH"
                            ? "border-rose-500/40 bg-rose-500/10"
                            : "border-border bg-muted/40"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 font-semibold text-[11px]">
                      <span className="flex items-center gap-1.5">
                        {et.can_buy_now ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                        ) : et.verdict === "WAIT_PULLBACK" ? (
                          <Clock className="h-3.5 w-3.5 text-amber-500" />
                        ) : (
                          <ShieldAlert className="h-3.5 w-3.5 text-rose-500" />
                        )}
                        {et.can_buy_now ? "Right Time to Enter (Buy)" : et.label}
                      </span>
                      <span className="font-mono text-[10px]">
                        Flow {et.flow_agree}/5 · 1:{et.rr_ratio.toFixed(1)}
                      </span>
                    </div>
                    {et.reasons && et.reasons.length > 0 && (
                      <ul className="space-y-0.5 text-[10.5px] text-muted-foreground">
                        {et.reasons.map((r, idx) => (
                          <li key={idx}>• {r}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}

                {/* Supp / Res / Seasonality / OB Grid */}
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <div className="rounded-md border border-border/70 bg-muted/25 p-2">
                    <div className="text-[9.5px] uppercase font-semibold text-emerald-600 dark:text-emerald-400">
                      Support (S1)
                    </div>
                    <div className="font-mono font-bold tabular-nums mt-0.5">
                      {sup ? `₹${fmtPrice(sup.level)}` : "—"}
                    </div>
                    <div className="text-[10px] text-muted-foreground">
                      {sup
                        ? `${sup.distance_pct.toFixed(1)}% below · ${sup.strength || 1} touches`
                        : "No zone"}
                    </div>
                  </div>

                  <div className="rounded-md border border-border/70 bg-muted/25 p-2">
                    <div className="text-[9.5px] uppercase font-semibold text-rose-600 dark:text-rose-400">
                      Resistance (R1)
                    </div>
                    <div className="font-mono font-bold tabular-nums mt-0.5">
                      {res ? `₹${fmtPrice(res.level)}` : "—"}
                    </div>
                    <div className="text-[10px] text-muted-foreground">
                      {res
                        ? `${res.distance_pct.toFixed(1)}% above · ${res.strength || 1} touches`
                        : "No zone"}
                    </div>
                  </div>

                  <div className="rounded-md border border-border/70 bg-muted/25 p-2">
                    <div className="text-[9.5px] uppercase font-semibold text-sky-600 dark:text-sky-400">
                      {seas ? `${seas.month_name} Seasonality` : "Current Seasonality"}
                    </div>
                    <div
                      className={`font-mono font-bold tabular-nums mt-0.5 ${
                        seas && seas.avg_return_pct >= 1
                          ? "text-emerald-600 dark:text-emerald-400"
                          : seas && seas.avg_return_pct <= -1
                            ? "text-rose-600 dark:text-rose-400"
                            : ""
                      }`}
                    >
                      {seas
                        ? `${seas.avg_return_pct >= 0 ? "+" : ""}${seas.avg_return_pct.toFixed(2)}% avg`
                        : "—"}
                    </div>
                    <div className="text-[10px] text-muted-foreground">
                      {seas
                        ? `${seas.win_rate.toFixed(0)}% win (${seas.sample_years}y)${
                            seas.current_year_return_pct != null
                              ? ` · Now ${seas.current_year_return_pct >= 0 ? "+" : ""}${seas.current_year_return_pct.toFixed(1)}%`
                              : ""
                          }`
                        : "Insufficient history"}
                    </div>
                  </div>

                  <div className="rounded-md border border-border/70 bg-muted/25 p-2">
                    <div className="text-[9.5px] uppercase font-semibold text-amber-600 dark:text-amber-400">
                      Order Block &amp; Plan
                    </div>
                    <div className="font-mono font-bold tabular-nums mt-0.5 truncate">
                      {ob ? `₹${fmtPrice(ob.bot)}–${fmtPrice(ob.top)}` : "—"}
                    </div>
                    <div className="text-[10px] text-muted-foreground truncate">
                      {et
                        ? `E ₹${fmtPrice(et.entry_price)} · SL ₹${fmtPrice(et.stop_loss)}`
                        : ob
                          ? `${ob.side} ${ob.status}`
                          : "No OB"}
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2 pt-1 border-t border-border">
                  <Link
                    href={`/orderblocks`}
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-primary hover:underline"
                  >
                    <Layers className="h-3 w-3" /> Open Order Blocks
                  </Link>
                  <Link
                    href={`/analysis?ticker=${encodeURIComponent(it.ticker)}`}
                    className="text-[11px] font-medium text-muted-foreground hover:text-foreground hover:underline"
                  >
                    Full Analysis →
                  </Link>
                </div>
              </>
            );
          })()}
        </div>
      )}
    </>
  );
}
