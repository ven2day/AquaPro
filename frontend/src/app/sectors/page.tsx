"use client";

import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { SectorRadarView } from "@/components/sectors/SectorRadarView";
import { CyclicalSeasonalityView } from "@/components/strategies/CyclicalSeasonalityView";
import { QuantStrategiesLab } from "@/components/strategies/QuantStrategiesLab";
import { UniversesDirectoryView } from "@/components/universes/UniversesDirectoryView";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Calendar, Flame, Layers, Loader2, Radar } from "lucide-react";

type MarketHubTab = "radar" | "seasonality" | "quant_lab" | "watchlists";

function normalizeMarketTab(raw: string | null): MarketHubTab {
  if (raw === "seasonality" || raw === "cyclical") return "seasonality";
  if (raw === "quant" || raw === "quant_lab" || raw === "pairs") return "quant_lab";
  if (raw === "watchlists" || raw === "universes" || raw === "swingers") return "watchlists";
  return "radar";
}

function MarketResearchHubInner() {
  const searchParams = useSearchParams();
  const urlTab = searchParams.get("tab");
  const [manualTab, setManualTab] = useState<MarketHubTab | null>(null);
  const [trackedUrlTab, setTrackedUrlTab] = useState<string | null>(urlTab);
  if (urlTab !== trackedUrlTab) {
    setTrackedUrlTab(urlTab);
    setManualTab(urlTab ? normalizeMarketTab(urlTab) : null);
  }
  const tab: MarketHubTab = manualTab ?? normalizeMarketTab(urlTab);
  const setTab = (next: MarketHubTab) => setManualTab(next);

  return (
    <div className="p-2.5 sm:p-3.5 max-w-[1720px] mx-auto space-y-2.5">
      <div className="rounded-md border border-border/80 bg-card/95 px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Radar className="h-4 w-4 text-primary shrink-0" />
          <h1 className="text-sm font-bold uppercase tracking-wider font-mono">
            Sector Rotation &amp; Research
          </h1>
          <Badge variant="outline" className="text-[10px] font-mono border-primary/35 text-primary">
            RRG · SEASONALITY · PAIRS · SWINGERS
          </Badge>
        </div>
        <span className="text-[10px] font-mono text-muted-foreground hidden md:inline">
          Relative strength vs NIFTY 50 · cyclical edge
        </span>
      </div>

      <Tabs value={tab} onValueChange={(v) => setTab(normalizeMarketTab(v))}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="radar" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Radar className="h-3 w-3" /> RRG Radar
          </TabsTrigger>
          <TabsTrigger value="seasonality" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Calendar className="h-3 w-3" /> Seasonality
          </TabsTrigger>
          <TabsTrigger value="quant_lab" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Layers className="h-3 w-3" /> Quant &amp; Pairs
          </TabsTrigger>
          <TabsTrigger value="watchlists" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Flame className="h-3 w-3" /> Lists &amp; Swingers
          </TabsTrigger>
        </TabsList>

        <TabsContent value="radar" className="mt-2">
          <SectorRadarView />
        </TabsContent>
        <TabsContent value="seasonality" className="mt-2">
          <CyclicalSeasonalityView />
        </TabsContent>
        <TabsContent value="quant_lab" className="mt-2">
          <QuantStrategiesLab />
        </TabsContent>
        <TabsContent value="watchlists" className="mt-2">
          <UniversesDirectoryView />
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function SectorRadarPage() {
  return (
    <Suspense
      fallback={
        <div className="p-6 text-sm text-muted-foreground flex items-center gap-2">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading Market Research Hub...
        </div>
      }
    >
      <MarketResearchHubInner />
    </Suspense>
  );
}
