"use client";

import { Suspense, useEffect, useState } from "react";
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
  const [tab, setTab] = useState<MarketHubTab>(() => normalizeMarketTab(urlTab));

  useEffect(() => {
    if (urlTab) setTab(normalizeMarketTab(urlTab));
  }, [urlTab]);

  return (
    <div className="p-4 sm:p-5 max-w-[1440px] mx-auto space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
            <Radar className="h-5 w-5 text-primary" />
            Market Research &amp; Rotation Hub
          </h1>
          <Badge variant="outline" className="text-[11px] font-mono">
            Sector RRG · Seasonality · Quant Pairs · CSV &amp; Swingers
          </Badge>
        </div>
      </div>

      <Tabs value={tab} onValueChange={(v) => setTab(normalizeMarketTab(v))}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="radar" className="gap-1.5 text-xs">
            <Radar className="h-3.5 w-3.5" /> Sector Radar &amp; RRG
          </TabsTrigger>
          <TabsTrigger value="seasonality" className="gap-1.5 text-xs">
            <Calendar className="h-3.5 w-3.5" /> Seasonality &amp; Monthly
          </TabsTrigger>
          <TabsTrigger value="quant_lab" className="gap-1.5 text-xs">
            <Layers className="h-3.5 w-3.5" /> Quant &amp; Pairs Lab
          </TabsTrigger>
          <TabsTrigger value="watchlists" className="gap-1.5 text-xs">
            <Flame className="h-3.5 w-3.5" /> Watchlists, Sectors &amp; Swingers
          </TabsTrigger>
        </TabsList>

        <TabsContent value="radar" className="mt-3">
          <SectorRadarView />
        </TabsContent>
        <TabsContent value="seasonality" className="mt-3">
          <CyclicalSeasonalityView />
        </TabsContent>
        <TabsContent value="quant_lab" className="mt-3">
          <QuantStrategiesLab />
        </TabsContent>
        <TabsContent value="watchlists" className="mt-3">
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
