"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { getSectorRadar } from "@/lib/api";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { AlertCircle, ExternalLink, LayoutGrid, RefreshCw } from "lucide-react";
import { errorMessage } from "@/lib/utils";

interface RadarSector {
  slug: string;
  name: string;
  short_name: string;
  potential_score: number;
  horizon: "TODAY" | "TOMORROW" | "FEW_DAYS" | "COOLING" | "AVOID";
  horizon_label: string;
  quadrant: "LEADING" | "IMPROVING" | "WEAKENING" | "LAGGING";
  ret_5d_pct: number;
  ret_20d_pct: number;
  top_pick?: { symbol: string } | null;
  top_stocks?: Array<{ symbol: string }>;
}

interface SectorRadarResponse {
  sectors?: RadarSector[];
}

const QUADRANT_STYLE: Record<RadarSector["quadrant"], string> = {
  LEADING: "border-emerald-500/35 bg-emerald-500/[0.06] text-emerald-700 dark:text-emerald-300",
  IMPROVING: "border-sky-500/35 bg-sky-500/[0.06] text-sky-700 dark:text-sky-300",
  WEAKENING: "border-amber-500/35 bg-amber-500/[0.06] text-amber-700 dark:text-amber-300",
  LAGGING: "border-rose-500/35 bg-rose-500/[0.06] text-rose-700 dark:text-rose-300",
};

export function SectorHeatmap() {
  const [sectors, setSectors] = useState<RadarSector[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [metric, setMetric] = useState<"score" | "20d" | "5d">("score");

  const load = (force = false) => {
    setLoading(true);
    setError(null);
    return getSectorRadar(force)
      .then((res) => {
        const list = (res as SectorRadarResponse)?.sectors || [];
        setSectors(list);
        if (list.length === 0) setError("No sector radar data available.");
      })
      .catch((err) => {
        setSectors([]);
        setError(errorMessage(err, "Unable to fetch Sector Radar"));
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    let active = true;
    getSectorRadar(false)
      .then((res) => {
        if (!active) return;
        const list = (res as SectorRadarResponse)?.sectors || [];
        setSectors(list);
        if (list.length === 0) setError("No sector radar data available.");
      })
      .catch((err) => {
        if (!active) return;
        setSectors([]);
        setError(errorMessage(err, "Unable to fetch Sector Radar"));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const topSectors = [...sectors]
    .sort((a, b) =>
      metric === "20d"
        ? b.ret_20d_pct - a.ret_20d_pct
        : metric === "5d"
          ? b.ret_5d_pct - a.ret_5d_pct
          : b.potential_score - a.potential_score,
    )
    .slice(0, 9);

  return (
    <Card className="py-0">
      <CardContent className="p-3.5 sm:p-4 space-y-3">
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-2">
            <LayoutGrid className="h-4 w-4 text-primary" />
            <h3 className="text-sm font-semibold">Sector Rotation Radar</h3>
            <span className="text-[11px] text-muted-foreground font-mono">RRG Top 9 Sectors</span>
          </div>
          <div className="flex items-center gap-1">
            {(
              [
                ["score", "Potential"],
                ["5d", "5D %"],
                ["20d", "20D %"],
              ] as const
            ).map(([k, lbl]) => (
              <Button
                key={k}
                type="button"
                size="sm"
                variant={metric === k ? "default" : "outline"}
                className="h-6 px-2 text-[11px]"
                onClick={() => setMetric(k)}
              >
                {lbl}
              </Button>
            ))}
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-6 w-6 p-0"
              onClick={() => void load(true)}
              disabled={loading}
              aria-label="Refresh sector radar"
            >
              <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
            </Button>
          </div>
        </div>

        {loading && sectors.length === 0 ? (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            {[0, 1, 2, 3, 4, 5].map((i) => (
              <div key={i} className="h-20 rounded-lg border border-border bg-muted/25 animate-pulse" />
            ))}
          </div>
        ) : topSectors.length > 0 ? (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            {topSectors.map((s) => {
              const retVal = metric === "20d" ? s.ret_20d_pct : s.ret_5d_pct;
              const up = retVal >= 0;
              return (
                <Link
                  key={s.slug}
                  href="/sectors"
                  className={`block p-2.5 rounded-lg border transition-colors hover:brightness-110 ${QUADRANT_STYLE[s.quadrant]}`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="font-semibold text-xs truncate">{s.short_name}</span>
                    <Badge variant="outline" className="text-[9px] font-mono px-1 py-0 border-current/35">
                      {s.quadrant}
                    </Badge>
                  </div>
                  <div className="flex items-baseline justify-between mt-1 font-mono tabular-nums">
                    <span className="text-base font-bold">
                      {Math.round(s.potential_score)}
                      <span className="text-[10px] font-normal opacity-75">/100</span>
                    </span>
                    <span className={`text-xs font-semibold ${up ? "text-emerald-500" : "text-rose-500"}`}>
                      {metric === "20d" ? "20D" : "5D"} {up ? "+" : ""}
                      {retVal.toFixed(1)}%
                    </span>
                  </div>
                  <p className="text-[10px] opacity-80 truncate mt-0.5 font-mono">
                    {s.horizon_label}
                    {s.top_pick?.symbol ? ` · ${s.top_pick.symbol}` : ""}
                  </p>
                </Link>
              );
            })}
          </div>
        ) : (
          <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-center space-y-2">
            <p className="text-xs text-amber-700 dark:text-amber-300 flex items-center justify-center gap-1.5">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" />
              {error || "Unable to load Sector Radar."}
            </p>
            <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => void load(true)}>
              <RefreshCw className="h-3 w-3 mr-1" /> Retry
            </Button>
          </div>
        )}

        <div className="pt-2 border-t border-border/60 flex items-center justify-between text-[11px] text-muted-foreground">
          <span>Matches full 619-stock RRG Sector Radar</span>
          <Link
            href="/sectors"
            className={buttonVariants({ size: "sm", variant: "ghost", className: "h-6 px-2 text-xs gap-1" })}
          >
            Full Sector Radar <ExternalLink className="h-3 w-3" />
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}
