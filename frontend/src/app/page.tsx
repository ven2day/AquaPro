"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { MarketOverview } from "@/components/dashboard/MarketOverview";
import { Watchlist } from "@/components/dashboard/Watchlist";
import { RecentAnalyses } from "@/components/dashboard/RecentAnalyses";
import { TodayPicks } from "@/components/dashboard/TodayPicks";
import { WorkflowGuide } from "@/components/dashboard/WorkflowGuide";
import { QuickActions } from "@/components/dashboard/QuickActions";
import { SectorHeatmap } from "@/components/dashboard/SectorHeatmap";
import { FIIDIIBanner } from "@/components/dashboard/FIIDIIBanner";
import { CalendarBanner } from "@/components/dashboard/CalendarBanner";
import { ConcentrationWidget } from "@/components/dashboard/ConcentrationWidget";
import { DailyVerdict } from "@/components/dashboard/DailyVerdict";
import { RegimeBadge } from "@/components/dashboard/RegimeBadge";
import { TickerSearch } from "@/components/TickerSearch";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { NextDayDeskPanel } from "@/components/dashboard/NextDayDeskPanel";
import { DataFreshnessBanner } from "@/components/dashboard/DataFreshnessBanner";

const InteractiveStockChart = dynamic(
  () => import("@/components/charts/InteractiveStockChart").then((m) => m.InteractiveStockChart),
  { ssr: false, loading: () => <div className="h-[400px] animate-pulse rounded-md bg-muted" /> },
);
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Button, buttonVariants } from "@/components/ui/button";
import { useRecommendationWorkflowStore } from "@/lib/store";
import {
  CandlestickChart,
  Calculator,
  Search,
  Sparkles,
  LayoutGrid,
  Compass,
  Radar,
  Clock,
} from "lucide-react";
import Link from "next/link";

function getISTHourMinute(): { hour: number; minute: number } {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(new Date());
  const hour = Number(parts.find((p) => p.type === "hour")?.value ?? 0) % 24;
  const minute = Number(parts.find((p) => p.type === "minute")?.value ?? 0);
  return { hour, minute };
}

function getGreeting() {
  const { hour } = getISTHourMinute();
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}

function getDayContext() {
  const { hour, minute } = getISTHourMinute();
  const totalMin = hour * 60 + minute;
  if (totalMin < 9 * 60) return "Pre-open — review picks & plan levels before 9:15 AM IST.";
  if (totalMin < 9 * 60 + 15) return "Opening bell in minutes — check gaps & top picks.";
  if (totalMin < 10 * 60 + 30) return "Opening hour — watch breakouts & volume confirmation.";
  if (totalMin < 14 * 60) return "Mid-session — stable window for swing setups.";
  if (totalMin < 15 * 60 + 30) return "Closing hour — review active positions & swings.";
  return "Post-market — review today's setups & prepare tomorrow's watchlist.";
}

export default function DashboardPage() {
  const router = useRouter();
  const workflow = useRecommendationWorkflowStore();
  const [jumpTicker, setJumpTicker] = useState("");
  const [chartOverride, setChartOverride] = useState<string | null>(null);
  const [calcOpen, setCalcOpen] = useState(false);

  const quickPicks = workflow.picks.slice(0, 6);
  const activeChartSymbol = (
    chartOverride ||
    workflow.selectedTicker ||
    workflow.picks[0]?.ticker ||
    "RELIANCE"
  ).toUpperCase();

  const targetTicker = (jumpTicker.trim() || activeChartSymbol).toUpperCase();

  return (
    <div className="p-3 sm:p-4 space-y-2.5 max-w-[1440px] mx-auto">
      {/* Compact Command Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
          <h1 className="text-lg sm:text-xl font-bold tracking-tight">Trader&apos;s Desk</h1>
          <span className="text-xs font-medium text-muted-foreground hidden sm:inline">
            · {getGreeting()}
          </span>
          <span className="text-xs text-muted-foreground hidden xl:inline">
            · {getDayContext()}
          </span>
        </div>

        {/* Desk Command Strip */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="w-48 sm:w-56">
            <TickerSearch
              value={jumpTicker}
              onChange={(val) => setJumpTicker(val.toUpperCase())}
              placeholder="Jump ticker (RELIANCE, NHPC)"
              className="h-8 text-xs"
            />
          </div>
          <Button
            type="button"
            size="sm"
            className="h-8 gap-1.5"
            onClick={() => router.push(`/analysis?ticker=${encodeURIComponent(targetTicker)}`)}
          >
            <Search className="h-3.5 w-3.5" aria-hidden="true" />
            Analyze {jumpTicker.trim() ? targetTicker : ""}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 gap-1.5 border-primary/40 text-primary hover:bg-primary/10"
            onClick={() => router.push(`/predictor?symbol=${encodeURIComponent(targetTicker)}`)}
          >
            <Radar className="h-3.5 w-3.5" aria-hidden="true" />
            Predict
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 gap-1.5"
            onClick={() => router.push(`/charts?ticker=${encodeURIComponent(targetTicker)}`)}
          >
            <CandlestickChart className="h-3.5 w-3.5" aria-hidden="true" />
            Chart
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 gap-1.5"
            onClick={() => setCalcOpen(true)}
            title="Position Size Calculator"
          >
            <Calculator className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">Size Calc</span>
          </Button>
          <Link
            href="/scanner"
            className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 gap-1.5" })}
          >
            <Radar className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">Scanner</span>
          </Link>
        </div>
      </div>

      {/* Live Index Tape & Data Freshness Audit */}
      <MarketOverview />
      <DataFreshnessBanner
        compact
        universeOverride={workflow.universe}
        showUniversePicker={false}
      />

      {/* Main Two-Column Trader's Desk Workspace */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
        {/* Left/Center Primary Desk (8 cols) */}
        <div className="xl:col-span-8 space-y-2.5 min-w-0">
          {/* Compact 2-up Telemetry Strip */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 items-stretch">
            <RegimeBadge />
            <FIIDIIBanner />
          </div>

          {/* Tabbed Workspace replaces long vertical scroll wall */}
          <Tabs defaultValue="desk" className="space-y-2.5">
            <TabsList className="flex flex-wrap !h-auto min-h-9 gap-1.5 w-full justify-start p-1.5 bg-card/85 border border-border rounded-xl">
              <TabsTrigger value="desk" className="flex-none gap-1.5 text-xs px-3 py-1.5 rounded-lg">
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                Verdict &amp; Top Picks
              </TabsTrigger>
              <TabsTrigger value="nextday" className="flex-none gap-1.5 text-xs px-3 py-1.5 rounded-lg">
                <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                Next-Day Loop &amp; Queue
              </TabsTrigger>
              <TabsTrigger value="chart" className="flex-none gap-1.5 text-xs px-3 py-1.5 rounded-lg">
                <CandlestickChart className="h-3.5 w-3.5" aria-hidden="true" />
                Live Chart ({activeChartSymbol})
              </TabsTrigger>
              <TabsTrigger value="macro" className="flex-none gap-1.5 text-xs px-3 py-1.5 rounded-lg">
                <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />
                Sectors, Events &amp; Risk
              </TabsTrigger>
              <TabsTrigger value="tools" className="flex-none gap-1.5 text-xs px-3 py-1.5 rounded-lg">
                <Compass className="h-3.5 w-3.5" aria-hidden="true" />
                Desk Shortcuts &amp; Playbook
              </TabsTrigger>
            </TabsList>

            <TabsContent value="desk" keepMounted className="space-y-2.5 mt-0">
              <DailyVerdict universe={workflow.universe} />
              <TodayPicks universe={workflow.universe} />
            </TabsContent>

            <TabsContent value="nextday" keepMounted className="space-y-2.5 mt-0">
              <NextDayDeskPanel />
            </TabsContent>

            <TabsContent value="chart" keepMounted className="space-y-3 mt-0">
              {quickPicks.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-xs text-muted-foreground">Load pick:</span>
                  {quickPicks.map((p) => (
                    <button
                      key={p.ticker}
                      type="button"
                      onClick={() => setChartOverride(p.ticker)}
                      className={`rounded-md border px-2 py-0.5 text-xs font-medium transition-colors ${
                        activeChartSymbol === p.ticker.toUpperCase()
                          ? "bg-accent text-accent-foreground border-primary/50"
                          : "bg-card hover:bg-muted border-border"
                      }`}
                    >
                      {p.ticker}
                    </button>
                  ))}
                </div>
              )}
              <InteractiveStockChart symbol={activeChartSymbol} height={420} />
            </TabsContent>

            <TabsContent value="macro" keepMounted className="space-y-4 mt-0">
              <ConcentrationWidget />
              <CalendarBanner />
              <SectorHeatmap />
            </TabsContent>

            <TabsContent value="tools" keepMounted className="space-y-4 mt-0">
              <QuickActions />
              <WorkflowGuide />
            </TabsContent>
          </Tabs>
        </div>

        {/* Right Persistent Watch & Activity Rail (4 cols) */}
        <aside aria-label="Watchlist and recent analyses" className="xl:col-span-4 space-y-2.5 min-w-0">
          <Watchlist />
          <RecentAnalyses />
        </aside>
      </div>

      <PositionSizeCalculator open={calcOpen} onClose={() => setCalcOpen(false)} ticker={targetTicker} />
    </div>
  );
}
