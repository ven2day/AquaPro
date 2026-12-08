"use client";

import { useCallback, useEffect, useState } from "react";
import { getMarketDataFreshness, refreshAllSymbols } from "@/lib/api";
import { UniversePicker } from "@/components/UniversePicker";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  RefreshCw,
} from "lucide-react";

interface SymbolFreshnessRow {
  ticker: string;
  symbol: string;
  status: "fresh" | "stale" | "ttl_expired" | "missing";
  source: string;
  fetched_at: string | null;
  fetched_at_ist: string | null;
  latest_bar: string | null;
  bars?: number;
  age_seconds: number | null;
}

interface FreshnessResponse {
  server_time_utc: string;
  server_time_ist: string;
  market_open: boolean;
  ttl_seconds: number;
  expected_trading_date: string;
  cache_stats: {
    entries: number;
    hits: number;
    misses: number;
    hit_rate_pct: number;
    oldest_fetched_at: string | null;
    newest_fetched_at: string | null;
  };
  last_bulk_refresh?: {
    universe: string;
    refreshed_at_ist: string;
    refreshed_ok: number;
    total_symbols: number;
    failed_count: number;
    stale_count: number;
  } | null;
  universe_coverage: {
    universe: string;
    period: string;
    total_symbols: number;
    cached_symbols: number;
    fresh_symbols: number;
    stale_symbols: number;
    missing_symbols: number;
    oldest_fetched_at: string | null;
    newest_fetched_at: string | null;
    oldest_bar_date: string | null;
    newest_bar_date: string | null;
    sources: Record<string, number>;
    stale_list: string[];
    missing_list: string[];
    symbols: SymbolFreshnessRow[];
  };
}

export function DataFreshnessBanner({
  defaultUniverse = "nifty100",
  universeOverride,
  showUniversePicker = true,
  compact = false,
}: {
  defaultUniverse?: string;
  universeOverride?: string;
  showUniversePicker?: boolean;
  compact?: boolean;
}) {
  const [localUniverse, setLocalUniverse] = useState(defaultUniverse);
  const universe = universeOverride || localUniverse;
  const [report, setReport] = useState<FreshnessResponse | null>(null);
  const [pulling, setPulling] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const loadStatus = useCallback(async (targetUniverse = universe) => {
    try {
      const res = (await getMarketDataFreshness(targetUniverse, "1y")) as FreshnessResponse;
      setReport(res);
    } catch {
      // ignore transient error
    }
  }, [universe]);

  useEffect(() => {
    void loadStatus(universe);
  }, [loadStatus, universe]);

  // Live poll backend freshness status (15s during market hours, 30s closed)
  const isMarketOpen = Boolean(report?.market_open);
  useEffect(() => {
    const ms = isMarketOpen ? 15000 : 30000;
    const timer = setInterval(() => {
      void loadStatus(universe);
    }, ms);
    return () => clearInterval(timer);
  }, [isMarketOpen, loadStatus, universe]);

  const handlePullAll = async () => {
    setPulling(true);
    try {
      const res = (await refreshAllSymbols(universe, "1y", true)) as {
        refreshed_ok?: number;
        total_symbols?: number;
        failed_count?: number;
        stale_count?: number;
        refreshed_at_ist?: string;
      };
      toast.success(
        `Refreshed ${res.refreshed_ok ?? 0}/${res.total_symbols ?? 0} symbols (${res.refreshed_at_ist || "just now"})`,
        {
          description:
            (res.failed_count || 0) > 0 || (res.stale_count || 0) > 0
              ? `${res.failed_count ?? 0} missing · ${res.stale_count ?? 0} lagging expected trading day`
              : "All universe symbols verified fresh.",
        },
      );
      await loadStatus(universe);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to pull fresh market data"));
    } finally {
      setPulling(false);
    }
  };

  if (!report) return null;

  const cov = report.universe_coverage;
  const hasGap = cov.missing_symbols > 0 || cov.stale_symbols > 0;
  const isCold = cov.cached_symbols === 0;
  const refreshedDisplay = cov.newest_fetched_at
    ? new Date(cov.newest_fetched_at).toLocaleString()
    : report.last_bulk_refresh?.refreshed_at_ist || "Not refreshed yet";

  const srcText = Object.entries(cov.sources || {})
    .map(([k, v]) => `${k.toUpperCase()}: ${v}`)
    .join(" · ");

  const sortedRows = [...(cov.symbols || [])].sort((a, b) => {
    const rank = { missing: 0, stale: 1, ttl_expired: 2, fresh: 3 };
    return (rank[a.status] ?? 9) - (rank[b.status] ?? 9);
  });

  return (
    <div
      className={`rounded-lg border px-3 py-1.5 text-xs ${
        hasGap || isCold
          ? "border-amber-500/40 bg-amber-500/5"
          : "border-emerald-500/35 bg-emerald-500/5"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          {hasGap || isCold ? (
            <AlertTriangle className="h-4 w-4 text-amber-500 shrink-0" aria-hidden="true" />
          ) : (
            <CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0" aria-hidden="true" />
          )}

          <span className="font-semibold">Market Data Freshness</span>

          <Badge
            variant="outline"
            className={`text-[11px] tabular-nums ${
              cov.fresh_symbols === cov.total_symbols
                ? "border-emerald-500/40 text-emerald-600 dark:text-emerald-400"
                : "border-amber-500/40 text-amber-600 dark:text-amber-400"
            }`}
          >
            {cov.fresh_symbols}/{cov.total_symbols} Fresh
          </Badge>

          {cov.stale_symbols > 0 && (
            <Badge variant="outline" className="text-[11px] border-amber-500/40 text-amber-600 dark:text-amber-400">
              {cov.stale_symbols} Stale/Expired
            </Badge>
          )}
          {cov.missing_symbols > 0 && (
            <Badge variant="outline" className="text-[11px] border-rose-500/40 text-rose-600 dark:text-rose-400">
              {cov.missing_symbols} Not Pulled
            </Badge>
          )}

          <span className="inline-flex items-center gap-1 text-muted-foreground tabular-nums">
            <Clock className="h-3 w-3" aria-hidden="true" />
            Refreshed: <strong className="text-foreground font-medium">{refreshedDisplay}</strong>
          </span>

          {!compact && (
            <span className="text-muted-foreground tabular-nums">
              · Bar: {cov.newest_bar_date || "—"} (Expected ≥ {report.expected_trading_date})
              {srcText ? ` · Feed: ${srcText}` : ""}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {showUniversePicker && (
            <UniversePicker
              variant="select"
              value={universe}
              onChange={(slug) => setLocalUniverse(slug)}
              disabled={pulling}
            />
          )}

          <Button
            type="button"
            size="sm"
            variant={hasGap || isCold ? "default" : "outline"}
            className="h-7 text-xs gap-1"
            onClick={handlePullAll}
            disabled={pulling}
          >
            <RefreshCw className={`h-3 w-3 ${pulling ? "animate-spin" : ""}`} aria-hidden="true" />
            {pulling ? "Pulling All…" : "Pull All Symbols"}
          </Button>

          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-7 text-xs gap-1"
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            Symbols ({cov.total_symbols})
          </Button>
        </div>
      </div>

      {expanded && (
        <div className="mt-2.5 pt-2.5 border-t border-border/60 max-h-60 overflow-y-auto">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-1.5">
            {sortedRows.map((row) => (
              <div
                key={row.symbol}
                className="flex items-center justify-between gap-2 rounded border border-border/60 bg-background/60 px-2 py-1 text-[11px] tabular-nums"
              >
                <div className="min-w-0 truncate">
                  <span className="font-semibold">{row.ticker}</span>
                  <span className="text-muted-foreground ml-1.5">
                    {row.source !== "none" ? row.source : "—"} · Bar {row.latest_bar || "None"}
                  </span>
                </div>
                <div className="shrink-0 flex items-center gap-1.5">
                  <span className="text-muted-foreground">
                    {row.fetched_at ? new Date(row.fetched_at).toLocaleTimeString() : "—"}
                  </span>
                  <Badge
                    variant="outline"
                    className={`text-[10px] ${
                      row.status === "fresh"
                        ? "border-emerald-500/40 text-emerald-600 dark:text-emerald-400"
                        : row.status === "missing"
                        ? "border-rose-500/40 text-rose-600 dark:text-rose-400"
                        : "border-amber-500/40 text-amber-600 dark:text-amber-400"
                    }`}
                  >
                    {row.status}
                  </Badge>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
