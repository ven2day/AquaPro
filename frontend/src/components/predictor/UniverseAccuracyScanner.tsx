"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { getUniverseSignalAudit } from "@/lib/api";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  ArrowDownUp,
  Loader2,
  Search,
  TrendingDown,
  TrendingUp,
} from "lucide-react";

type WindowKey = "1y" | "2y" | "3y" | "5y";

type UniverseSymbolRow = {
  symbol: string;
  ticker: string;
  current_price: number;
  as_of_date: string;
  history_bars: number;
  today_signal: "BUY" | "SELL" | "WAIT";
  buy_votes: number;
  sell_votes: number;
  today_triggers: Array<{ strategy_id: string; short_name: string; signal: "BUY" | "SELL" }>;
  focus_strategy_id?: string | null;
  focus_strategy_name?: string | null;
  focus_windows: Record<
    WindowKey,
    { win_rate_pct?: number | null; wins: number; signals: number; avg_return_pct?: number | null }
  >;
};

type UniverseAuditPayload = {
  universe: string;
  universe_count: number;
  audited_count: number;
  active_buy_count: number;
  active_sell_count: number;
  partial?: boolean;
  rows: UniverseSymbolRow[];
};

const WINDOW_LABELS: { key: WindowKey; label: string }[] = [
  { key: "1y", label: "1Y" },
  { key: "2y", label: "2Y" },
  { key: "3y", label: "3Y" },
  { key: "5y", label: "5Y" },
];

type SortKey = "accuracy" | "avg_ret" | "1y" | "2y" | "3y" | "5y" | "symbol" | "price";

function accColor(rate?: number | null): string {
  if (rate == null) return "text-muted-foreground";
  if (rate >= 60) return "text-emerald-600 dark:text-emerald-400 font-semibold";
  if (rate >= 50) return "text-sky-600 dark:text-sky-400 font-semibold";
  return "text-rose-600 dark:text-rose-400 font-semibold";
}

function fmtPct(v?: number | null): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
}

export function UniverseAccuracyScanner({
  universe,
  onUniverseChange,
  horizon,
  mode,
  selectedSymbol,
  onSelectSymbol,
}: {
  universe: string;
  onUniverseChange: (slug: string) => void;
  horizon: 5 | 10 | 20;
  mode: "trades" | "all_bars";
  selectedSymbol: string;
  onSelectSymbol: (sym: string) => void;
}) {
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<UniverseAuditPayload | null>(null);
  const [signalFilter, setSignalFilter] = useState<"ACTIVE" | "BUY" | "SELL" | "ALL">("ACTIVE");
  const [rankWindow, setRankWindow] = useState<WindowKey>("1y");
  const [sortBy, setSortBy] = useState<SortKey>("accuracy");
  const [sortDesc, setSortDesc] = useState(true);
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(60);

  const load = useCallback(
    async (forceRefresh = false) => {
      setLoading(true);
      try {
        const res = (await getUniverseSignalAudit({
          universe,
          horizon,
          mode,
          forceRefresh,
        })) as UniverseAuditPayload;
        setData(res);
      } catch (err) {
        toast.error(errorMessage(err, "Failed to load universe accuracy scanner"));
      } finally {
        setLoading(false);
      }
    },
    [universe, horizon, mode],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  useEffect(() => {
    if (!data?.partial) return;
    const t = setTimeout(() => void load(false), 25000);
    return () => clearTimeout(t);
  }, [data?.partial, load]);

  const rows = useMemo(() => {
    if (!data?.rows) return [];
    const q = query.trim().toUpperCase();
    const filtered = data.rows.filter((r) => {
      if (signalFilter === "ACTIVE" && r.today_signal === "WAIT") return false;
      if (signalFilter === "BUY" && r.today_signal !== "BUY") return false;
      if (signalFilter === "SELL" && r.today_signal !== "SELL") return false;
      if (q && !r.symbol.includes(q) && !(r.focus_strategy_name || "").toUpperCase().includes(q)) {
        return false;
      }
      return true;
    });

    return [...filtered].sort((a, b) => {
      let cmp = 0;
      if (sortBy === "symbol") {
        cmp = a.symbol.localeCompare(b.symbol);
      } else if (sortBy === "price") {
        cmp = a.current_price - b.current_price;
      } else if (sortBy === "avg_ret") {
        cmp = (a.focus_windows?.[rankWindow]?.avg_return_pct ?? -99) - (b.focus_windows?.[rankWindow]?.avg_return_pct ?? -99);
      } else {
        const wk: WindowKey = sortBy === "accuracy" ? rankWindow : sortBy;
        const aw = a.focus_windows?.[wk];
        const bw = b.focus_windows?.[wk];
        const aQual = (aw?.signals || 0) >= 4 ? 1 : 0;
        const bQual = (bw?.signals || 0) >= 4 ? 1 : 0;
        if (aQual !== bQual && sortDesc) {
          cmp = aQual - bQual;
        } else {
          cmp = (aw?.win_rate_pct ?? -1) - (bw?.win_rate_pct ?? -1);
          if (cmp === 0) cmp = (aw?.signals || 0) - (bw?.signals || 0);
        }
      }
      return sortDesc ? -cmp : cmp;
    });
  }, [data, query, signalFilter, sortBy, sortDesc, rankWindow]);

  const toggleSort = (key: SortKey) => {
    if (sortBy === key) {
      setSortDesc((v) => !v);
    } else {
      setSortBy(key);
      setSortDesc(key !== "symbol");
    }
  };

  return (
    <div className="space-y-4">
      <GlobalUniverseBar
        universe={universe}
        onUniverseChange={onUniverseChange}
        onRefresh={() => void load(true)}
        loading={loading}
        lastUpdatedLabel={
          data
            ? `${data.audited_count}/${data.universe_count} audited · ${data.active_buy_count} BUY / ${data.active_sell_count} SELL today${data.partial ? " (completing in background...)" : ""}`
            : undefined
        }
      />

      <Card>
        <CardHeader className="pb-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="text-base">
                Universe Live Signals Ranked by Proven Historical Accuracy ({horizon}D Horizon)
              </CardTitle>
              <p className="text-xs text-muted-foreground mt-0.5">
                Filter &amp; sort every symbol by real past win rates (`1Y–5Y`). Click any symbol row to open its full 6-model interactive workspace.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative w-44">
                <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-2.5" />
                <Input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Symbol or strategy..."
                  className="h-8 pl-8 text-xs"
                />
              </div>

              <div className="inline-flex rounded-lg border bg-muted/40 p-0.5 text-xs">
                {(["ACTIVE", "BUY", "SELL", "ALL"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => {
                      setSignalFilter(f);
                      setLimit(60);
                    }}
                    className={`px-2 py-1 rounded-md transition-colors ${
                      signalFilter === f
                        ? "bg-background font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {f === "ACTIVE"
                      ? `Calls (${(data?.active_buy_count || 0) + (data?.active_sell_count || 0)})`
                      : f === "BUY"
                        ? `BUY (${data?.active_buy_count || 0})`
                        : f === "SELL"
                          ? `SELL (${data?.active_sell_count || 0})`
                          : `All (${data?.audited_count || 0})`}
                  </button>
                ))}
              </div>

              <div className="inline-flex rounded-lg border bg-muted/40 p-0.5 text-xs font-mono">
                {WINDOW_LABELS.map((w) => (
                  <button
                    key={w.key}
                    type="button"
                    onClick={() => {
                      setRankWindow(w.key);
                      setSortBy("accuracy");
                      setSortDesc(true);
                    }}
                    className={`px-2 py-1 rounded-md transition-colors ${
                      rankWindow === w.key
                        ? "bg-background font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {w.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </CardHeader>

        <CardContent className="overflow-x-auto">
          {loading && !data ? (
            <div className="py-12 flex items-center justify-center gap-2 text-xs sm:text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin text-primary" />
              Scanning universe historical accuracy...
            </div>
          ) : (
            <>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>
                      <button type="button" onClick={() => toggleSort("symbol")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Symbol <ArrowDownUp className="h-3 w-3" />
                      </button>
                    </TableHead>
                    <TableHead>Today Call</TableHead>
                    <TableHead>Best / Active Model</TableHead>
                    {(["1y", "2y", "3y", "5y"] as const).map((wk) => (
                      <TableHead key={wk} className="text-right">
                        <button type="button" onClick={() => toggleSort(wk)} className="inline-flex items-center gap-1 hover:text-foreground">
                          {wk.toUpperCase()} <ArrowDownUp className="h-3 w-3" />
                        </button>
                      </TableHead>
                    ))}
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleSort("avg_ret")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Avg {rankWindow.toUpperCase()} <ArrowDownUp className="h-3 w-3" />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">Open</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.slice(0, limit).map((row) => {
                    const isSel = selectedSymbol === row.symbol;
                    const isBuy = row.today_signal === "BUY";
                    const isSell = row.today_signal === "SELL";
                    const rankCell = row.focus_windows?.[rankWindow];
                    return (
                      <TableRow
                        key={row.symbol}
                        onClick={() => onSelectSymbol(row.symbol)}
                        className={`cursor-pointer hover:bg-muted/50 ${isSel ? "bg-primary/10" : ""}`}
                      >
                        <TableCell>
                          <div className="font-semibold text-xs sm:text-sm">{row.symbol}</div>
                          <div className="text-[11px] font-mono text-muted-foreground">₹{row.current_price}</div>
                        </TableCell>
                        <TableCell>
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
                            {isBuy && <TrendingUp className="h-3 w-3 mr-1" />}
                            {isSell && <TrendingDown className="h-3 w-3 mr-1" />}
                            {row.today_signal}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-xs">
                          <div className="font-medium">{row.focus_strategy_name || "—"}</div>
                          {row.today_triggers.length > 1 && (
                            <div className="text-[10px] text-muted-foreground">
                              {row.today_triggers.map((t) => t.short_name).join(", ")}
                            </div>
                          )}
                        </TableCell>
                        {(["1y", "2y", "3y", "5y"] as const).map((wk) => {
                          const c = row.focus_windows?.[wk];
                          return (
                            <TableCell key={wk} className="text-right font-mono text-xs whitespace-nowrap">
                              {c?.win_rate_pct != null ? (
                                <>
                                  <span className={accColor(c.win_rate_pct)}>{c.win_rate_pct.toFixed(0)}%</span>{" "}
                                  <span className="text-[10px] text-muted-foreground">({c.wins}/{c.signals})</span>
                                </>
                              ) : (
                                "—"
                              )}
                            </TableCell>
                          );
                        })}
                        <TableCell
                          className={`text-right font-mono text-xs ${
                            (rankCell?.avg_return_pct ?? 0) > 0
                              ? "text-emerald-500"
                              : (rankCell?.avg_return_pct ?? 0) < 0
                                ? "text-rose-500"
                                : "text-muted-foreground"
                          }`}
                        >
                          {fmtPct(rankCell?.avg_return_pct)}
                        </TableCell>
                        <TableCell className="text-right">
                          <Button type="button" variant={isSel ? "default" : "outline"} size="sm" className="h-7 px-2 text-xs">
                            Analyze
                          </Button>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                  {rows.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={9} className="text-center py-8 text-xs text-muted-foreground">
                        No symbols matched current filter.
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>

              {rows.length > limit && (
                <div className="pt-3 flex justify-center">
                  <Button type="button" variant="outline" size="sm" onClick={() => setLimit((v) => v + 60)}>
                    Show More ({rows.length - limit} remaining)
                  </Button>
                </div>
              )}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
