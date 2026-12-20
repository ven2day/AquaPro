"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { getSectorRotation } from "@/lib/api";
import { Card, CardContent } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Loader2, LayoutGrid, RefreshCw, AlertCircle, ExternalLink } from "lucide-react";
import { sectorHeatmapColor, splitStatusColor, statusColors } from "@/lib/status-colors";
import { errorMessage } from "@/lib/utils";

interface Sector {
  sector: string;
  avg_return_pct: number;
  stocks_analyzed: number;
  top_stocks: string[];
  signal: string;
}

/** GET /api/strategies/cyclical/sector-rotation (backend/cyclical.py analyze_sector_rotation). */
interface SectorRotationResponse {
  period_months: number;
  sectors: Sector[];
  top_sectors: Sector[];
  bottom_sectors: Sector[];
}

// Months of performance shown when the heatmap first loads (0 = YTD)
const INITIAL_PERIOD = 3;

// Convert return % to a color intensity
function getSectorColor(returnPct: number) {
  return sectorHeatmapColor(returnPct);
}

export function SectorHeatmap() {
  const [sectors, setSectors] = useState<Sector[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [period, setPeriod] = useState<number>(INITIAL_PERIOD);

  // Fetches sectors; callers that need the spinner set `loading` first.
  const fetchSectors = (months: number) => {
    setError(null);
    return getSectorRotation(months === 0 ? 12 : months, months === 0)
      .then((data) => {
        const list = (data as SectorRotationResponse).sectors || [];
        setSectors(list);
        if (list.length === 0) {
          setError("No sector performance data returned.");
        }
      })
      .catch((err) => {
        setSectors([]);
        setError(errorMessage(err, "Unable to fetch sector rotation data."));
      })
      .finally(() => setLoading(false));
  };

  const load = (months: number = period) => {
    setLoading(true);
    return fetchSectors(months);
  };

  // Load the initial period once on mount; the buttons reload on demand.
  useEffect(() => {
    let cancelled = false;
    getSectorRotation(INITIAL_PERIOD)
      .then((data) => {
        if (cancelled) return;
        const list = (data as SectorRotationResponse).sectors || [];
        setError(list.length === 0 ? "No sector performance data returned." : null);
        setSectors(list);
      })
      .catch((err) => {
        if (cancelled) return;
        setSectors([]);
        setError(errorMessage(err, "Unable to fetch sector rotation data."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2">
            <LayoutGrid className="h-4 w-4 text-muted-foreground" />
            <h3 className="text-sm font-semibold">Sector Heatmap</h3>
            <span className="text-xs text-muted-foreground">
              ({period === 0 ? `${new Date().getFullYear()} YTD` : `${period}-month performance`})
            </span>
          </div>
          <div className="flex gap-1">
            {[
              { val: 0, label: "YTD" },
              { val: 1, label: "1M" },
              { val: 3, label: "3M" },
              { val: 6, label: "6M" },
            ].map((opt) => (
              <Button
                key={opt.label}
                size="sm"
                variant={period === opt.val ? "default" : "outline"}
                className="h-6 px-2 text-xs"
                onClick={() => { setPeriod(opt.val); load(opt.val); }}
                disabled={loading}
              >
                {opt.label}
              </Button>
            ))}
            <Button
              size="sm"
              variant="ghost"
              className="h-6 w-6 p-0"
              onClick={() => load()}
              disabled={loading}
              aria-label="Refresh sector heatmap"
            >
              {loading ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
            </Button>
          </div>
        </div>

        {loading && sectors.length === 0 && (
          <div className="py-6 text-center">
            <Loader2 className="h-5 w-5 animate-spin mx-auto text-muted-foreground" />
            <p className="text-xs text-muted-foreground mt-2">Fetching sector data...</p>
          </div>
        )}

        {sectors.length > 0 && (
          <div className="grid grid-cols-3 gap-2">
            {sectors.map((s) => {
              const colors = getSectorColor(s.avg_return_pct);
              return (
                <Link
                  key={s.sector}
                  href="/sectors"
                  className={`block p-3 rounded-lg border ${colors.bg} ${colors.text} ${colors.border} transition-all hover:scale-[1.03] cursor-pointer`}
                  title={`${s.sector}: ${s.avg_return_pct >= 0 ? "+" : ""}${s.avg_return_pct}%\nTop stocks: ${s.top_stocks.join(", ")}`}
                >
                  <p className="font-semibold text-sm">{s.sector}</p>
                  <p className="text-lg font-bold">
                    {s.avg_return_pct >= 0 ? "+" : ""}{s.avg_return_pct.toFixed(1)}%
                  </p>
                  <p className="text-[10px] opacity-75 truncate">
                    {s.top_stocks.slice(0, 3).join(", ")}
                  </p>
                </Link>
              );
            })}
          </div>
        )}

        {!loading && sectors.length === 0 && (
          <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-center space-y-2">
            <p className="text-xs text-amber-700 dark:text-amber-300 flex items-center justify-center gap-1.5">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" />
              {error || "Unable to load sector data."}
            </p>
            <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => load()}>
              <RefreshCw className="h-3 w-3 mr-1" /> Retry
            </Button>
          </div>
        )}

        {sectors.length > 0 && (
          <div className="mt-3 pt-3 border-t flex items-center justify-between text-xs text-muted-foreground">
            <div className="flex items-center gap-3">
              <div className="flex items-center gap-1">
                <div className="w-3 h-3 rounded bg-red-400"></div>
                <span>Weak</span>
              </div>
              <div className="flex items-center gap-1">
                <div className={`w-3 h-3 rounded ${splitStatusColor(statusColors.bullish).bg} border ${splitStatusColor(statusColors.bullish).border}`}></div>
                <span>Flat</span>
              </div>
              <div className="flex items-center gap-1">
                <div className="w-3 h-3 rounded bg-green-400"></div>
                <span>Strong</span>
              </div>
            </div>
            <Link
              href="/sectors"
              className={buttonVariants({ size: "sm", variant: "ghost", className: "h-6 px-2 text-xs gap-1" })}
            >
              Sector Radar <ExternalLink className="h-3 w-3" />
            </Link>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
