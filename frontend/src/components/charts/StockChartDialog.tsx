"use client";

import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ExternalLink } from "lucide-react";
import Link from "next/link";
import { InteractiveStockChart, type TradePlanLines } from "./InteractiveStockChart";

interface StockChartDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  symbol: string | null;
  defaultInterval?: "1d" | "2h" | "4h" | string;
  defaultPeriod?: string;
  subtitle?: string;
  supportResistance?: { support?: number; resistance?: number };
  tradePlanLines?: TradePlanLines;
}

export function StockChartDialog({
  open,
  onOpenChange,
  symbol,
  defaultInterval = "4h",
  defaultPeriod = "3mo",
  subtitle,
  supportResistance,
  tradePlanLines,
}: StockChartDialogProps) {
  const clean = (symbol || "").trim().toUpperCase();

  return (
    <Dialog open={open && Boolean(clean)} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-5xl w-[95vw] p-4 sm:p-5">
        <DialogHeader className="pb-1">
          <div className="flex flex-wrap items-center justify-between gap-2 pr-6">
            <div className="flex items-center gap-2 flex-wrap">
              <DialogTitle className="text-base font-bold tracking-tight">
                {clean} — 2H / 4H / 1D Bar Chart
              </DialogTitle>
              <Badge variant="outline" className="text-[10px] font-mono uppercase">
                Default {defaultInterval.toUpperCase()}
              </Badge>
              {subtitle && <span className="text-xs text-muted-foreground">{subtitle}</span>}
            </div>
            {clean && (
              <Link href={`/charts?ticker=${encodeURIComponent(clean)}`}>
                <Button type="button" variant="outline" size="sm" className="h-7 text-xs gap-1">
                  <ExternalLink className="h-3 w-3" /> Full Chart Page
                </Button>
              </Link>
            )}
          </div>
        </DialogHeader>
        {clean && (
          <InteractiveStockChart
            key={`${clean}-${defaultInterval}`}
            symbol={clean}
            height={420}
            defaultInterval={defaultInterval}
            defaultPeriod={defaultPeriod}
            supportResistance={supportResistance}
            tradePlanLines={tradePlanLines}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
