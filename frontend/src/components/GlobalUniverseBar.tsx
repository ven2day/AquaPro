"use client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useUniverseStore, type RecommendationInterval, type UniverseBreakdown } from "@/lib/store";
import { Loader2, Radio, RefreshCw } from "lucide-react";

interface GlobalUniverseBarProps {
  universe: string;
  onUniverseChange: (slug: string) => void;
  interval?: RecommendationInterval;
  onIntervalChange?: (iv: RecommendationInterval) => void;
  liveMode?: boolean;
  onLiveModeChange?: (live: boolean) => void;
  onRefresh?: () => void;
  loading?: boolean;
  lastUpdatedLabel?: string | null;
  activeRegime?: string | null;
  breakdown?: UniverseBreakdown | null;
  disabled?: boolean;
}

export function GlobalUniverseBar({
  universe,
  interval,
  onIntervalChange,
  liveMode,
  onLiveModeChange,
  onRefresh,
  loading = false,
  lastUpdatedLabel,
  activeRegime,
  breakdown,
  disabled = false,
}: GlobalUniverseBarProps) {
  const universeItems = useUniverseStore((s) => s.items);
  const activeOption = universeItems.find((u) => u.slug === universe);
  const scopeLabel = activeOption?.label || universe.toUpperCase();

  return (
    <div className="rounded-xl border border-border bg-card/90 px-3.5 py-2.5 shadow-xs flex flex-col lg:flex-row lg:items-center justify-between gap-2.5">
      {/* Left: Read-only Active Scope indicator (controlled globally from top bar) */}
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Scope:
        </span>
        <Badge variant="outline" className="text-xs font-medium bg-background">
          {scopeLabel}
          {activeOption ? ` (${activeOption.count})` : ""}
        </Badge>
        {breakdown && (universe === "nifty100_plus_csv" || universe === "unified") && (
          <span className="text-[11px] text-muted-foreground">
            {breakdown.total_symbols} unique
            {breakdown.nifty50_symbols ? ` · ${breakdown.nifty50_symbols} N50` : ""}
            {breakdown.custom_csv_symbols > 0 ? ` · ${breakdown.custom_csv_symbols} CSV` : ""}
          </span>
        )}
      </div>

      {/* Right: Timeframe + Live Auto-Refresh + Manual Refresh */}
      <div className="flex flex-wrap items-center gap-2">
        {interval && onIntervalChange && (
          <div className="inline-flex items-center rounded-lg border border-border bg-muted/40 p-0.5">
            {(["1d", "4h", "2h"] as const).map((tf) => (
              <button
                key={tf}
                type="button"
                disabled={disabled || loading}
                onClick={() => onIntervalChange(tf)}
                className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                  interval === tf
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {tf === "1d" ? "1D Daily" : tf === "4h" ? "4H Swing" : "2H Intraday"}
              </button>
            ))}
          </div>
        )}

        {activeRegime && (
          <Badge variant="outline" className="text-[11px] font-medium">
            Regime: {activeRegime}
          </Badge>
        )}

        {onLiveModeChange !== undefined && (
          <Button
            type="button"
            size="sm"
            variant={liveMode ? "default" : "outline"}
            onClick={() => onLiveModeChange(!liveMode)}
            className={`h-8 text-xs gap-1.5 ${
              liveMode ? "bg-emerald-600 hover:bg-emerald-700 text-white border-emerald-600" : ""
            }`}
            title="Auto-refreshes every 60s with live DhanHQ quotes during NSE hours; keeps active list & timeframe synced post-close (₹0 AI cost)"
          >
            <span
              className={`h-2 w-2 rounded-full ${
                liveMode ? "bg-white animate-pulse" : "bg-muted-foreground/50"
              }`}
            />
            <Radio className="h-3.5 w-3.5" />
            {liveMode ? "Live Mode: ON" : "Live Mode: Paused"}
          </Button>
        )}

        {onRefresh && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 text-xs gap-1.5"
            onClick={onRefresh}
            disabled={loading || disabled}
          >
            {loading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            Refresh Now
          </Button>
        )}

        {lastUpdatedLabel && (
          <span className="text-[11px] text-muted-foreground tabular-nums">
            {lastUpdatedLabel}
          </span>
        )}
      </div>
    </div>
  );
}
