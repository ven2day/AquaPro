"use client";

import { useState } from "react";
import Link from "next/link";
import { runAutoScannerNow } from "@/lib/api";
import type { TerminalAutoScanStatus, TerminalCalendarPayload } from "./types";
import type { AnalysisHistoryItem } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Calendar, Cpu, ExternalLink, Play, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";

export function DeskOpsRail({
  autoScan,
  calendar,
  analyses,
  onSelectTicker,
  onScanCompleted,
}: {
  autoScan: TerminalAutoScanStatus | null;
  calendar: TerminalCalendarPayload | null;
  analyses: AnalysisHistoryItem[];
  onSelectTicker: (ticker: string) => void;
  onScanCompleted: () => void;
}) {
  const [running, setRunning] = useState(false);

  const handleRunScan = async () => {
    setRunning(true);
    try {
      const res = (await runAutoScannerNow()) as { alerts_saved?: number; short_term_count?: number; long_term_count?: number };
      toast.success(`Auto-scan complete`, {
        description: `ST: ${res.short_term_count ?? 0} · LT: ${res.long_term_count ?? 0} · Alerts saved: ${res.alerts_saved ?? 0}`,
      });
      onScanCompleted();
    } catch (e) {
      toast.error(errorMessage(e, "Auto-scan failed"));
    } finally {
      setRunning(false);
    }
  };

  const mktEvents = calendar?.market_events || [];
  const earnEvents = calendar?.earnings || [];
  const cfg = autoScan?.config;
  const rt = autoScan?.runtime;

  return (
    <div className="rounded-lg border border-border/80 bg-card/95 flex flex-col min-h-[328px] overflow-hidden divide-y divide-border/70">
      {/* 1. Zero-AI Auto-Scan Engine */}
      <div className="px-3 py-2.5 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="text-xs font-semibold flex items-center gap-1.5 truncate">
            <Cpu className="h-3.5 w-3.5 text-primary" />
            Auto-Scan Daemon
          </span>
          <div className="flex items-center gap-1">
            <Badge
              variant="outline"
              className={`text-[9px] font-mono px-1.5 py-0 ${
                cfg?.enabled ? "border-emerald-500/45 text-emerald-500 bg-emerald-500/10" : "text-muted-foreground"
              }`}
            >
              {cfg?.enabled ? `ON · ${cfg.interval_minutes}m` : "OFF"}
            </Badge>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={running}
              className="h-6 px-2 text-[10px] font-mono gap-1"
              onClick={() => void handleRunScan()}
            >
              {running ? <RefreshCw className="h-2.5 w-2.5 animate-spin" /> : <Play className="h-2.5 w-2.5" />}
              Scan
            </Button>
          </div>
        </div>
        <div className="grid grid-cols-3 gap-1.5 font-mono text-center tabular-nums">
          <div className="rounded border border-border/60 bg-muted/20 py-1">
            <div className="text-[9px] text-muted-foreground">CYCLES</div>
            <div className="text-xs font-bold">{rt?.cycles_completed ?? 0}</div>
          </div>
          <div className="rounded border border-border/60 bg-muted/20 py-1">
            <div className="text-[9px] text-muted-foreground">ALERTS</div>
            <div className="text-xs font-bold">{autoScan?.recent_alerts_count ?? 0}</div>
          </div>
          <div className="rounded border border-border/60 bg-muted/20 py-1">
            <div className="text-[9px] text-muted-foreground">QUEUE</div>
            <div className="text-xs font-bold">{autoScan?.queued_orders_count ?? 0}</div>
          </div>
        </div>
        {rt?.last_scan_at_ist && (
          <div className="text-[10px] font-mono text-muted-foreground truncate">
            Last: {rt.last_scan_at_ist}
          </div>
        )}
      </div>

      {/* 2. Upcoming Macro & Earnings Catalysts */}
      <div className="px-3 py-2 space-y-1.5">
        <div className="flex items-center justify-between text-[11px] font-semibold">
          <span className="flex items-center gap-1.5">
            <Calendar className="h-3 w-3 text-muted-foreground" />
            Upcoming Catalysts
          </span>
          <span className="text-[10px] font-mono text-muted-foreground">14d</span>
        </div>
        {mktEvents.length === 0 && earnEvents.length === 0 ? (
          <p className="text-[10px] font-mono text-muted-foreground">No major macro events in next 14 days.</p>
        ) : (
          <div className="space-y-1 max-h-20 overflow-y-auto custom-scrollbar">
            {mktEvents.slice(0, 2).map((ev, i) => (
              <div key={`m-${i}`} className="flex items-center justify-between text-[10px] font-mono">
                <span className="truncate text-foreground">{ev.name}</span>
                <span className="text-amber-400 shrink-0 ml-2">{ev.date ? String(ev.date).slice(5) : "—"}</span>
              </div>
            ))}
            {earnEvents.slice(0, 2).map((er, i) => (
              <button
                key={`e-${i}`}
                type="button"
                onClick={() => onSelectTicker(er.ticker)}
                className="w-full flex items-center justify-between text-[10px] font-mono hover:text-primary"
              >
                <span className="truncate">{er.ticker} Results</span>
                <span className="text-muted-foreground shrink-0 ml-2">{er.event_date ? String(er.event_date).slice(5) : "—"}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {/* 3. Recent AI Deep Analyses */}
      <div className="flex-1 px-3 py-2 space-y-1.5 overflow-y-auto custom-scrollbar">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-semibold">Recent AI Debates</span>
          <Link href="/predictor?tab=debate" className="text-[10px] text-primary hover:underline inline-flex items-center gap-0.5">
            New <ExternalLink className="h-2.5 w-2.5" />
          </Link>
        </div>
        {analyses.length === 0 ? (
          <p className="text-[10px] font-mono text-muted-foreground pt-1">
            No multi-agent debates run yet.
          </p>
        ) : (
          <div className="space-y-1">
            {analyses.slice(0, 4).map((a) => (
              <Link
                key={a.task_id}
                href={`/analysis/${a.task_id}`}
                className="flex items-center justify-between rounded px-2 py-1 bg-muted/25 hover:bg-muted/50 text-[11px] font-mono transition-colors"
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span className="font-bold text-foreground truncate">{a.ticker}</span>
                  <span className="text-[10px] text-muted-foreground shrink-0">{a.trade_date}</span>
                </div>
                <Badge
                  variant="outline"
                  className={`shrink-0 text-[9px] px-1 py-0 ${
                    a.signal?.includes("BUY")
                      ? "border-emerald-500/40 text-emerald-500"
                      : a.signal?.includes("SELL")
                        ? "border-rose-500/40 text-rose-500"
                        : "border-amber-500/40 text-amber-500"
                  }`}
                >
                  {a.signal}
                </Badge>
              </Link>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
