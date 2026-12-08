"use client";

import { useCallback, useEffect, useState } from "react";
import { getMarketStatus } from "@/lib/api";
import type { MarketStatus } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { TrendingUp, TrendingDown, RefreshCw, Clock } from "lucide-react";

export function MarketOverview() {
  const [data, setData] = useState<MarketStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const loadStatus = useCallback(async (forceRefresh = false) => {
    if (forceRefresh) setRefreshing(true);
    try {
      const d = (await getMarketStatus(forceRefresh)) as MarketStatus;
      setData(d);
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      if (forceRefresh) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadStatus(false);
  }, [loadStatus]);

  // Live poll index quotes automatically (15s while market open, 60s closed)
  const isLiveSession = data?.session === "open" || data?.session === "pre_market" || data?.session === "closing_hour";
  useEffect(() => {
    const ms = isLiveSession ? 15000 : 60000;
    const timer = setInterval(() => {
      void loadStatus(isLiveSession);
    }, ms);
    return () => clearInterval(timer);
  }, [isLiveSession, loadStatus]);

  if (failed) {
    return (
      <div
        role="status"
        className="flex items-center justify-between gap-3 p-4 bg-card rounded-xl border border-border text-sm text-muted-foreground"
      >
        <span>Market status feed unavailable right now.</span>
      </div>
    );
  }

  if (!data) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label="Loading market overview"
        className="flex flex-wrap gap-4 p-4 bg-card rounded-xl border border-border animate-pulse"
      >
        <div className="h-7 w-24 bg-muted rounded-full" />
        <div className="h-7 w-48 bg-muted rounded" />
        <div className="h-7 w-48 bg-muted rounded" />
      </div>
    );
  }

  const sessionColors: Record<string, string> = {
    open: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30",
    pre_market: "bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30",
    closing_hour: "bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30",
    post_market: "bg-sky-500/15 text-sky-700 dark:text-sky-400 border-sky-500/30",
    closed: "bg-rose-500/15 text-rose-700 dark:text-rose-400 border-rose-500/30",
  };

  const formatChange = (change: number, pct: number) => {
    const up = change >= 0;
    const color = up ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400";
    const sign = up ? "+" : "";
    const Icon = up ? TrendingUp : TrendingDown;
    return (
      <span className={`inline-flex items-center gap-1 text-sm font-medium tabular-nums ${color}`}>
        <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        {sign}{change.toFixed(2)} ({sign}{pct.toFixed(2)}%)
      </span>
    );
  };

  const refreshedAt = data.data_refreshed_at
    ? new Date(data.data_refreshed_at).toLocaleTimeString()
    : data.data_refreshed_at_ist || null;

  return (
    <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-1.5 px-3 py-1.5 bg-card rounded-lg border border-border">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <Badge variant="outline" className={`gap-1.5 ${sessionColors[data.session] || sessionColors.closed}`}>
          {isLiveSession && (
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" aria-hidden="true" />
          )}
          {data.session.replace("_", " ").toUpperCase()}
        </Badge>

        <div className="flex items-center gap-2">
          <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">NIFTY 50</span>
          <span className="font-mono font-semibold tabular-nums">{data.nifty.price.toLocaleString("en-IN")}</span>
          {formatChange(data.nifty.change, data.nifty.change_percent)}
        </div>

        <div className="flex items-center gap-2">
          <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">BANK NIFTY</span>
          <span className="font-mono font-semibold tabular-nums">{data.banknifty.price.toLocaleString("en-IN")}</span>
          {formatChange(data.banknifty.change, data.banknifty.change_percent)}
        </div>
      </div>

      <div className="flex items-center gap-2 text-xs text-muted-foreground tabular-nums">
        {data.nifty.latest_bar && (
          <span>Bar: <strong className="text-foreground font-medium">{data.nifty.latest_bar}</strong></span>
        )}
        {refreshedAt && (
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3 w-3" aria-hidden="true" />
            {refreshedAt}
          </span>
        )}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs gap-1"
          onClick={() => void loadStatus(true)}
          disabled={refreshing}
          title="Force refresh index quotes"
        >
          <RefreshCw className={`h-3 w-3 ${refreshing ? "animate-spin" : ""}`} aria-hidden="true" />
          Live
        </Button>
      </div>
    </div>
  );
}
