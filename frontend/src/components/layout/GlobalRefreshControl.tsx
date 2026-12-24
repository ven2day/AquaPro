"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getMarketDataFreshness, invalidateApiCache, refreshAllSymbols } from "@/lib/api";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { errorMessage, formatISTDateTime } from "@/lib/utils";
import { toast } from "sonner";
import { AlertTriangle, CheckCircle2, Clock, RefreshCw } from "lucide-react";

interface SymbolFreshnessRow {
  ticker: string;
  symbol: string;
  status: "fresh" | "stale" | "ttl_expired" | "missing";
  source: string;
  latest_bar: string | null;
}

interface FreshnessResponse {
  market_open: boolean;
  expected_trading_date: string;
  effective_refreshed_at_ist?: string | null;
  last_bulk_refresh?: {
    refreshed_at?: string;
    refreshed_at_ist: string;
  } | null;
  universe_coverage: {
    universe: string;
    total_symbols: number;
    cached_symbols: number;
    fresh_symbols: number;
    stale_symbols: number;
    missing_symbols: number;
    newest_fetched_at: string | null;
    newest_bar_date: string | null;
    sources: Record<string, number>;
    symbols: SymbolFreshnessRow[];
  };
}

export function GlobalRefreshControl({ compact = false }: { compact?: boolean }) {
  const universe = useRecommendationWorkflowStore((s) => s.universe) || "nifty100_plus_csv";
  const interval = useRecommendationWorkflowStore((s) => s.interval) || "1d";
  const period = interval === "1d" ? "1y" : "6mo";

  const [report, setReport] = useState<FreshnessResponse | null>(null);
  const [pulling, setPulling] = useState(false);
  const [open, setOpen] = useState(false);
  const [showSymbols, setShowSymbols] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const lastRefreshMarkerRef = useRef<string | null>(null);

  const loadStatus = useCallback(async () => {
    try {
      const res = (await getMarketDataFreshness(universe, period, interval)) as FreshnessResponse;
      setReport(res);
      const marker = `${res?.universe_coverage?.newest_fetched_at || ""}|${res?.effective_refreshed_at_ist || ""}`;
      if (lastRefreshMarkerRef.current !== null && marker !== lastRefreshMarkerRef.current) {
        invalidateApiCache("/api/recommend");
        invalidateApiCache("/api/orderblocks");
        invalidateApiCache("/api/strategies/support-resistance");
        invalidateApiCache("/api/daily-verdict");
        invalidateApiCache("/api/watchlist");
        invalidateApiCache("/api/predictor");
        window.dispatchEvent(new Event("aquapro:data-refreshed"));
      }
      lastRefreshMarkerRef.current = marker;
    } catch {
      // ignore transient error
    }
  }, [universe, period, interval]);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  const isMarketOpen = Boolean(report?.market_open);
  useVisibleInterval(() => {
    void loadStatus();
  }, isMarketOpen ? 15_000 : 30_000);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  const handleRefreshAll = async () => {
    setPulling(true);
    try {
      const res = (await refreshAllSymbols(universe, period, true, interval)) as {
        refreshed_ok?: number;
        total_symbols?: number;
        failed_count?: number;
        stale_count?: number;
        refreshed_at_ist?: string;
      };
      invalidateApiCache();
      toast.success(
        `Refreshed ${res.refreshed_ok ?? 0}/${res.total_symbols ?? 0} symbols (${res.refreshed_at_ist || "just now"})`,
        {
          description:
            (res.failed_count || 0) > 0 || (res.stale_count || 0) > 0
              ? `${res.failed_count ?? 0} missing · ${res.stale_count ?? 0} lagging expected trading day`
              : "All universe symbols verified fresh.",
        },
      );
      await loadStatus();
      window.dispatchEvent(new Event("aquapro:data-refreshed"));
    } catch (e) {
      toast.error(errorMessage(e, "Failed to refresh market data"));
    } finally {
      setPulling(false);
    }
  };

  const cov = report?.universe_coverage;
  const hasGap = cov ? cov.missing_symbols > 0 || cov.stale_symbols > 0 : false;
  const newestIso = [cov?.newest_fetched_at, report?.last_bulk_refresh?.refreshed_at]
    .filter((v): v is string => Boolean(v))
    .sort()
    .pop();
  const refreshedDisplay =
    report?.effective_refreshed_at_ist ||
    (newestIso ? formatISTDateTime(newestIso) : report?.last_bulk_refresh?.refreshed_at_ist) ||
    "Not refreshed yet";

  const srcText = Object.entries(cov?.sources || {})
    .map(([k, v]) => `${k.toUpperCase()}: ${v}`)
    .join(" · ");

  const sortedRows = [...(cov?.symbols || [])].sort((a, b) => {
    const rank = { missing: 0, stale: 1, ttl_expired: 2, fresh: 3 };
    return (rank[a.status] ?? 9) - (rank[b.status] ?? 9);
  });

  return (
    <div ref={wrapRef} className="relative inline-flex items-center">
      <div className="inline-flex items-center rounded-lg border border-border bg-secondary/40 p-0.5 gap-0.5">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          title="Market Data Freshness & Symbol Coverage"
          className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium transition-colors hover:bg-background/80 ${
            hasGap ? "text-amber-600 dark:text-amber-400" : "text-emerald-600 dark:text-emerald-400"
          }`}
        >
          {hasGap ? (
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          ) : (
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          )}
          {cov && !compact && (
            <span className="tabular-nums text-[11px] font-mono">
              {cov.fresh_symbols}/{cov.total_symbols}
            </span>
          )}
        </button>

        <Button
          type="button"
          size="sm"
          variant={hasGap ? "default" : "ghost"}
          className="h-6 px-2 text-xs gap-1"
          onClick={() => void handleRefreshAll()}
          disabled={pulling}
          title={`Pull fresh market data for ${universe} (${interval.toUpperCase()})`}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${pulling ? "animate-spin" : ""}`} aria-hidden="true" />
          <span className={compact ? "text-xs" : "hidden xl:inline text-xs"}>
            {pulling ? "Pulling…" : "Refresh"}
          </span>
        </Button>
      </div>

      {open && report && cov && (
        <div className="absolute right-0 top-full mt-2 w-[360px] sm:w-[430px] rounded-xl border border-border bg-popover p-3.5 shadow-xl z-50 text-xs space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="font-semibold flex items-center gap-1.5">
              {hasGap ? (
                <AlertTriangle className="h-4 w-4 text-amber-500" />
              ) : (
                <CheckCircle2 className="h-4 w-4 text-emerald-500" />
              )}
              <span>Market Data Freshness</span>
            </div>
            <Badge variant="outline" className="text-[10px] font-mono">
              {universe} · {interval.toUpperCase()}
            </Badge>
          </div>

          <div className="flex flex-wrap gap-1.5">
            <Badge variant="outline" className="text-[11px] border-emerald-500/40 text-emerald-600 dark:text-emerald-400">
              {cov.fresh_symbols}/{cov.total_symbols} Fresh
            </Badge>
            {cov.stale_symbols > 0 && (
              <Badge variant="outline" className="text-[11px] border-amber-500/40 text-amber-600 dark:text-amber-400">
                {cov.stale_symbols} Stale
              </Badge>
            )}
            {cov.missing_symbols > 0 && (
              <Badge variant="outline" className="text-[11px] border-rose-500/40 text-rose-600 dark:text-rose-400">
                {cov.missing_symbols} Missing
              </Badge>
            )}
          </div>

          <div className="text-[11px] text-muted-foreground space-y-1">
            <div className="flex items-center gap-1.5">
              <Clock className="h-3 w-3 shrink-0" />
              <span>
                Refreshed: <strong className="text-foreground">{refreshedDisplay}</strong> ({isMarketOpen ? "NSE Live" : "Post-Close"})
              </span>
            </div>
            <div>
              Bar: <strong className="text-foreground">{cov.newest_bar_date || "—"}</strong> (Expected ≥ {report.expected_trading_date})
              {srcText ? ` · ${srcText}` : ""}
            </div>
          </div>

          <div className="flex items-center justify-between pt-1 border-t border-border/60">
            <button
              type="button"
              onClick={() => setShowSymbols((s) => !s)}
              className="text-[11px] text-primary hover:underline"
            >
              {showSymbols ? "Hide Symbols" : `Inspect Symbols (${cov.total_symbols})`}
            </button>
            <Button
              type="button"
              size="sm"
              className="h-7 text-xs gap-1"
              onClick={() => void handleRefreshAll()}
              disabled={pulling}
            >
              <RefreshCw className={`h-3 w-3 ${pulling ? "animate-spin" : ""}`} />
              {pulling ? "Pulling All…" : "Pull All Symbols"}
            </Button>
          </div>

          {showSymbols && (
            <div className="max-h-48 overflow-y-auto grid grid-cols-2 gap-1 pt-1 border-t border-border/60">
              {sortedRows.slice(0, 60).map((row) => (
                <div
                  key={row.ticker}
                  className="flex items-center justify-between rounded border px-2 py-1 text-[10px] font-mono"
                >
                  <span className="truncate font-semibold">{row.ticker}</span>
                  <span
                    className={
                      row.status === "fresh"
                        ? "text-emerald-600 dark:text-emerald-400"
                        : "text-amber-600 dark:text-amber-400"
                    }
                  >
                    {row.latest_bar || row.status}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
