"use client";

import { useEffect, useState } from "react";
import { getDailyVerdict } from "@/lib/api";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  TrendingUp,
  AlertTriangle,
  ShieldX,
  CheckCircle2,
  XCircle,
  ChevronDown,
  ChevronUp,
  type LucideIcon,
} from "lucide-react";
import { statusColors } from "@/lib/status-colors";

// GET /api/daily-verdict/ (backend/daily_verdict.py compute_daily_verdict).
type DailyVerdictResponse = {
  verdict: "GREEN" | "YELLOW" | "RED";
  label: "TRADE" | "SELECTIVE" | "STAND DOWN";
  universe?: string;
  action: string;
  caution_flags: string[];
  favorable_flags: string[];
  recommended_position_size_pct: number;
  max_trades_today: number;
  min_conviction_required: "HIGH" | "MEDIUM" | "LOW";
  reasoning: string;
  filter_results: Record<string, unknown>;
  computed_at: string;
};

const verdictStyles: Record<string, {
  bg: string;
  border: string;
  text: string;
  icon: LucideIcon;
  pillBg: string;
  iconWrap: string;
}> = {
  GREEN: {
    bg: "bg-card/95",
    border: "border-border border-l-4 border-l-emerald-500",
    text: "text-emerald-600 dark:text-emerald-400",
    icon: TrendingUp,
    pillBg: "bg-emerald-600",
    iconWrap: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border border-emerald-500/30",
  },
  YELLOW: {
    bg: "bg-card/95",
    border: "border-border border-l-4 border-l-amber-500",
    text: "text-amber-600 dark:text-amber-400",
    icon: AlertTriangle,
    pillBg: "bg-amber-600",
    iconWrap: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border border-amber-500/30",
  },
  RED: {
    bg: "bg-card/95",
    border: "border-border border-l-4 border-l-rose-500",
    text: "text-rose-600 dark:text-rose-400",
    icon: ShieldX,
    pillBg: "bg-rose-600",
    iconWrap: "bg-rose-500/15 text-rose-600 dark:text-rose-400 border border-rose-500/30",
  },
};

export function DailyVerdict({ universe = "nifty100" }: { universe?: string }) {
  const [verdict, setVerdict] = useState<DailyVerdictResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retryKey, setRetryKey] = useState(0);
  const [expanded, setExpanded] = useState(false);

  const [prevUniverse, setPrevUniverse] = useState(universe);
  if (universe !== prevUniverse) {
    setPrevUniverse(universe);
    setLoading(true);
    setErrorMsg(null);
  }

  useEffect(() => {
    let cancelled = false;
    setErrorMsg(null);
    getDailyVerdict(universe)
      .then((data) => {
        if (!cancelled) {
          setVerdict(data as DailyVerdictResponse);
          setErrorMsg(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : "Failed to load daily verdict");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [universe, retryKey]);

  if (loading) {
    return (
      <Card className="py-0 border border-border border-l-4 border-l-muted-foreground/30">
        <CardContent className="px-3.5 py-2.5 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 flex-1">
            <div className="h-7 w-7 rounded-lg bg-muted animate-pulse shrink-0" />
            <div className="space-y-1.5 flex-1 max-w-xl">
              <div className="flex items-center gap-2">
                <div className="h-3.5 w-24 rounded bg-muted animate-pulse" />
                <div className="h-3.5 w-16 rounded bg-muted animate-pulse" />
                <div className="h-3.5 w-48 rounded bg-muted animate-pulse hidden sm:block" />
              </div>
              <div className="h-3 w-64 rounded bg-muted/70 animate-pulse" />
            </div>
          </div>
          <span className="text-[11px] font-mono text-muted-foreground shrink-0">
            Computing {universe.toUpperCase()}…
          </span>
        </CardContent>
      </Card>
    );
  }

  if (!verdict) {
    if (!errorMsg) return null;
    return (
      <Card className="border border-amber-500/40 bg-amber-500/[0.04]">
        <CardContent className="px-3.5 py-2.5 flex items-center justify-between gap-2.5 text-xs">
          <span className="text-muted-foreground truncate">{errorMsg}</span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 text-xs shrink-0"
            onClick={() => {
              setLoading(true);
              setRetryKey((k) => k + 1);
            }}
          >
            Retry
          </Button>
        </CardContent>
      </Card>
    );
  }

  const style = verdictStyles[verdict.verdict] || verdictStyles.YELLOW;
  const Icon = style.icon;
  const sizePct = Math.round(verdict.recommended_position_size_pct * 100);
  const cautionFlags = verdict.caution_flags || [];
  const favorableFlags = verdict.favorable_flags || [];
  const universeLabel = (verdict.universe || universe).toUpperCase();

  return (
    <Card className={`py-0 border ${style.border} ${style.bg}`}>
      <CardContent className="px-3 py-2">
        {/* Compact single-strip header */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-2.5 min-w-0 flex-1">
            <div className={`${style.iconWrap} rounded-lg p-1.5 shrink-0 mt-0.5`}>
              <Icon className="h-4 w-4" aria-hidden="true" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[10px] uppercase tracking-wider text-muted-foreground font-semibold">
                  Today&apos;s Verdict
                </span>
                <Badge variant="outline" className="h-4 px-1.5 text-[10px] font-mono">
                  {universeLabel}
                </Badge>
                <span className={`text-sm font-bold leading-none ${style.text}`}>{verdict.label}</span>
                <Badge className={`${style.pillBg} text-white text-[10px] h-4 px-1.5`}>{verdict.verdict}</Badge>
                <span className="text-xs text-foreground/85 truncate">
                  — {verdict.action}
                </span>
              </div>

              {(cautionFlags.length > 0 || favorableFlags.length > 0) && (
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                  {cautionFlags.map((f: string, i: number) => (
                    <span
                      key={`c-${i}`}
                      className="inline-flex items-center gap-1 rounded-md bg-background/60 border border-red-500/25 px-1.5 py-0.5 text-red-700 dark:text-red-300"
                    >
                      <XCircle className="h-3 w-3 text-red-500 shrink-0" aria-hidden="true" />
                      {f}
                    </span>
                  ))}
                  {favorableFlags.map((f: string, i: number) => (
                    <span
                      key={`f-${i}`}
                      className="inline-flex items-center gap-1 rounded-md bg-background/60 border border-emerald-500/25 px-1.5 py-0.5 text-emerald-700 dark:text-emerald-300"
                    >
                      <CheckCircle2 className="h-3 w-3 text-emerald-500 shrink-0" aria-hidden="true" />
                      {f}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <div className="text-right tabular-nums leading-tight">
              <div className="text-xs font-semibold">
                <span className="text-muted-foreground font-normal mr-1">Size</span>
                <span className={style.text}>{sizePct}%</span>
              </div>
              <p className="text-[11px] text-muted-foreground">
                max {verdict.max_trades_today} trade{verdict.max_trades_today !== 1 ? "s" : ""}
              </p>
            </div>

            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-7 px-2 text-xs gap-1"
              onClick={() => setExpanded(!expanded)}
              aria-expanded={expanded}
            >
              {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              <span>{expanded ? "Hide" : "Why"}</span>
            </Button>
          </div>
        </div>

        {expanded && (
          <div className="mt-2.5 pt-2.5 border-t border-current/15 space-y-2.5 text-xs">
            <div className="grid grid-cols-3 gap-2">
              <div className={`p-2 rounded ${statusColors.surfaceInsetLight}`}>
                <p className="text-[11px] text-muted-foreground">Min Conviction</p>
                <p className="font-semibold">{verdict.min_conviction_required}</p>
              </div>
              <div className={`p-2 rounded ${statusColors.surfaceInsetLight}`}>
                <p className="text-[11px] text-muted-foreground">Caution Flags</p>
                <p className="font-semibold">{cautionFlags.length}</p>
              </div>
              <div className={`p-2 rounded ${statusColors.surfaceInsetLight}`}>
                <p className="text-[11px] text-muted-foreground">Favorable Flags</p>
                <p className="font-semibold">{favorableFlags.length}</p>
              </div>
            </div>

            <div className="text-[11px] text-muted-foreground flex flex-wrap gap-x-4 gap-y-1">
              <span><strong>2+ caution</strong> → STAND DOWN</span>
              <span><strong>1 caution</strong> → SELECTIVE</span>
              <span><strong>1+ favorable, 0 caution</strong> → TRADE</span>
              <span><strong>2+ favorable</strong> → AGGRESSIVE</span>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
