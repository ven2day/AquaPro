"use client";

import { useEffect, useState } from "react";
import { getAnalysisHistory } from "@/lib/api";
import type { AnalysisHistoryItem } from "@/lib/types";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import Link from "next/link";

const signalColors: Record<string, string> = {
  BUY: "bg-green-500/20 text-green-400 border-green-500/30",
  "STRONG BUY": "bg-green-500/20 text-green-400 border-green-500/30",
  OVERWEIGHT: "bg-green-500/15 text-green-300 border-green-500/20",
  HOLD: "bg-yellow-500/20 text-yellow-400 border-yellow-500/30",
  SELL: "bg-red-500/20 text-red-400 border-red-500/30",
  SHORT: "bg-red-500/20 text-red-400 border-red-500/30",
  UNDERWEIGHT: "bg-red-500/15 text-red-300 border-red-500/20",
};

export function RecentAnalyses() {
  const [analyses, setAnalyses] = useState<AnalysisHistoryItem[]>([]);

  useEffect(() => {
    getAnalysisHistory(5).then((data) => setAnalyses(data as AnalysisHistoryItem[])).catch(() => {});
  }, []);

  return (
    <Card className="py-0 gap-1.5">
      <CardHeader className="px-3 pt-2.5 pb-1">
        <CardTitle className="text-base">Recent Analyses</CardTitle>
      </CardHeader>
      <CardContent className="px-3 pb-2.5 pt-0 space-y-1.5">
        {analyses.length === 0 ? (
          <p className="text-xs text-muted-foreground text-center py-3">
            No analyses yet. <Link href="/analysis" className="text-primary hover:underline">Run your first analysis</Link>
          </p>
        ) : (
          analyses.map((a) => (
            <Link key={a.task_id} href={`/analysis/${a.task_id}`} className="block">
              <div className="flex items-center justify-between px-2.5 py-1.5 rounded-md bg-muted/50 hover:bg-muted transition-colors text-xs">
                <div>
                  <span className="font-medium text-sm">{a.ticker}</span>
                  <span className="text-xs text-muted-foreground ml-2">{a.trade_date}</span>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant="outline" className={`h-4 px-1.5 text-[10px] ${signalColors[a.signal] || ""}`}>
                    {a.signal}
                  </Badge>
                  {a.duration_seconds && (
                    <span className="text-xs text-muted-foreground tabular-nums">
                      {Math.round(a.duration_seconds)}s
                    </span>
                  )}
                </div>
              </div>
            </Link>
          ))
        )}
      </CardContent>
    </Card>
  );
}
