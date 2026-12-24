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
    <div className="rounded-md border border-border/80 bg-card/95 px-2.5 py-1.5 flex flex-col lg:flex-row lg:items-center justify-between gap-2 font-mono">
      {/* Left: Read-only Active Scope indicator (controlled globally from top bar) */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
          Scope:
        </span>
        <Badge variant="outline" className="text-[10px] font-mono bg-background/80">
          {scopeLabel}
          {activeOption ? ` (${activeOption.count})` : ""}
        </Badge>
        {breakdown && (universe === "nifty100_plus_csv" || universe === "unified") && (
          <span className="text-[10px] text-muted-foreground tabular-nums">
            {breakdown.total_symbols} unique
            {breakdown.nifty50_symbols ? ` · ${breakdown.nifty50_symbols} N50` : ""}
            {breakdown.custom_csv_symbols > 0 ? ` · ${breakdown.custom_csv_symbols} CSV` : ""}
          </span>
        )}
      </div>

      {/* Right: Timeframe + Live Auto-Refresh + Manual Refresh */}
      <div className="flex flex-wrap items-center gap-1.5">
        {interval && onIntervalChange && (
          <div className="inline-flex items-center rounded border border-border/80 bg-muted/35 p-0.5">
            {(["1d", "4h", "2h"] as const).map((tf) => (
              <button
                key={tf}
                type="button"
                disabled={disabled || loading}
                onClick={() => onIntervalChange(tf)}
                className={`px-2 py-0.5 rounded-sm text-[10px] font-mono uppercase tracking-wide transition-colors ${
                  interval === tf
                    ? "bg-background text-foreground font-bold border border-border/70"
                    : "text-muted-foreground hover:text-foreground border border-transparent"
                }`}
              >
                {tf === "1d" ? "1D" : tf === "4h" ? "4H" : "2H"}
              </button>
            ))}
          </div>
        )}

        {activeRegime && (
          <Badge variant="outline" className="text-[10px] font-mono uppercase">
            Regime: {activeRegime}
          </Badge>
        )}

        {onLiveModeChange !== undefined && (
          <Button
            type="button"
            size="sm"
            variant={liveMode ? "default" : "outline"}
            onClick={() => onLiveModeChange(!liveMode)}
            className={`h-7 px-2 text-[10px] font-mono uppercase tracking-wide gap-1 ${
              liveMode ? "bg-emerald-600 hover:bg-emerald-700 text-white border-emerald-600" : ""
            }`}
            title="Auto-refreshes every 60s with live DhanHQ quotes during NSE hours; keeps active list & timeframe synced post-close (₹0 AI cost)"
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                liveMode ? "bg-white animate-pulse" : "bg-muted-foreground/50"
              }`}
            />
            <Radio className="h-3 w-3" />
            {liveMode ? "Live: ON" : "Live: Off"}
          </Button>
        )}

        {onRefresh && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 px-2 text-[10px] font-mono uppercase tracking-wide gap-1"
            onClick={onRefresh}
            disabled={loading || disabled}
          >
            {loading ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <RefreshCw className="h-3 w-3" />
            )}
            Refresh
          </Button>
        )}

        {lastUpdatedLabel && (
          <span className="text-[10px] text-muted-foreground tabular-nums">
            {lastUpdatedLabel}
          </span>
        )}
      </div>
    </div>
  );
}
