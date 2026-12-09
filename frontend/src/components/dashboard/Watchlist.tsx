"use client";

import { useEffect, useRef, useState } from "react";
import { getWatchlist, getMarketStatus, addToWatchlist, removeFromWatchlist } from "@/lib/api";
import type { WatchlistItem } from "@/lib/types";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Plus, X, TrendingUp, TrendingDown } from "lucide-react";
import { toast } from "sonner";
import Link from "next/link";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { formatISTTime } from "@/lib/utils";

export function Watchlist() {
  const [items, setItems] = useState<WatchlistItem[]>([]);
  const [newTicker, setNewTicker] = useState("");
  const [loading, setLoading] = useState(true);
  const [isMarketOpen, setIsMarketOpen] = useState(false);
  const [pollMs, setPollMs] = useState<number | null>(null);
  const [lastSyncedAt, setLastSyncedAt] = useState<Date | null>(null);
  const marketOpenRef = useRef(false);

  // Fetches the list; callers that need the spinner set `loading` first.
  const fetchItems = (opts?: { live?: boolean; quiet?: boolean }) => {
    getWatchlist(Boolean(opts?.live))
      .then((data) => {
        setItems(data as WatchlistItem[]);
        setLastSyncedAt(new Date());
      })
      .catch(() => {
        if (!opts?.quiet) toast.error("Failed to load watchlist");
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
        const openNow = Boolean((ms as { is_open?: boolean })?.is_open);
        marketOpenRef.current = openNow;
        setIsMarketOpen(openNow);
        setPollMs(openNow ? 15_000 : 60_000);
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
      refresh();
    } catch {
      toast.error("Failed to remove ticker");
    }
  };

  return (
    <Card className="py-0 gap-1.5">
      <CardHeader className="px-3 pt-2.5 pb-1">
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-base">Watchlist</CardTitle>
          <span className="inline-flex items-center gap-1 text-[10px] text-muted-foreground tabular-nums">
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
              <div key={i} className="h-8 bg-muted rounded animate-pulse" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <p className="text-sm text-muted-foreground text-center py-4">
            No tickers in watchlist. Add one above.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="text-xs">Ticker</TableHead>
                <TableHead className="text-xs text-right">Price</TableHead>
                <TableHead className="text-xs text-right">Change</TableHead>
                <TableHead className="text-xs w-8"></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => (
                <TableRow key={item.ticker}>
                  <TableCell className="py-1.5">
                    <Link href={`/analysis?ticker=${item.ticker}`} className="hover:underline">
                      <div>
                        <span className="font-medium text-xs sm:text-sm">{item.ticker}</span>
                        <span className="text-[11px] text-muted-foreground block truncate max-w-[140px]">{item.name}</span>
                      </div>
                    </Link>
                  </TableCell>
                  <TableCell className="text-right font-sans text-xs sm:text-sm py-1.5 tabular-nums">
                    {item.price ? `₹${item.price.toLocaleString()}` : "-"}
                  </TableCell>
                  <TableCell className="text-right py-1.5 tabular-nums">
                    {item.change_percent != null ? (
                      <span className={`text-xs sm:text-sm flex items-center justify-end gap-1 ${
                        item.change_percent >= 0 ? "text-green-400" : "text-red-400"
                      }`}>
                        {item.change_percent >= 0 ? <TrendingUp className="h-3 w-3" /> : <TrendingDown className="h-3 w-3" />}
                        {item.change_percent >= 0 ? "+" : ""}{item.change_percent.toFixed(2)}%
                      </span>
                    ) : "-"}
                  </TableCell>
                  <TableCell className="py-1.5">
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 w-6 p-0"
                      onClick={() => handleRemove(item.ticker)}
                      aria-label={`Remove ${item.ticker} from watchlist`}
                    >
                      <X className="h-3 w-3" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}
