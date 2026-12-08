"use client";

import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { TickerSearch } from "@/components/TickerSearch";
import { HelpSection } from "@/components/HelpSection";
import { InteractiveStockChart } from "@/components/charts/InteractiveStockChart";
import { chartsHelp } from "@/lib/help-content";
import { useRecommendationWorkflowStore } from "@/lib/store";

function ChartsPageInner() {
  const searchParams = useSearchParams();
  const workflow = useRecommendationWorkflowStore();
  const urlTicker = searchParams.get("ticker") || "";

  const initialSymbol = (urlTicker || workflow.selectedTicker || workflow.picks[0]?.ticker || "RELIANCE").toUpperCase();
  const [inputTicker, setInputTicker] = useState(initialSymbol);
  const [activeSymbol, setActiveSymbol] = useState(initialSymbol);
  const [trackedUrlTicker, setTrackedUrlTicker] = useState(urlTicker);

  if (urlTicker !== trackedUrlTicker) {
    setTrackedUrlTicker(urlTicker);
    if (urlTicker) {
      const upper = urlTicker.toUpperCase();
      setInputTicker(upper);
      setActiveSymbol(upper);
    }
  }

  const submitSymbol = (sym?: string) => {
    const next = (sym ?? inputTicker).trim().toUpperCase();
    if (!next) return;
    setInputTicker(next);
    setActiveSymbol(next);
  };

  const quickPicks = workflow.picks.slice(0, 6);

  return (
    <div className="p-4 sm:p-6 space-y-5 max-w-7xl mx-auto">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Charts &amp; Technical Indicators</h1>
        <p className="text-sm text-muted-foreground">
          StockSahi TradingView Lightweight Charts with 40+ interactive indicators, strategy presets, sub-panes, and support/resistance lines
        </p>
      </div>

      <div className="flex flex-wrap gap-3 items-end">
        <div className="w-72">
          <label htmlFor="chart-ticker-input" className="text-xs text-muted-foreground mb-1 block">
            NSE / BSE Symbol
          </label>
          <TickerSearch
            id="chart-ticker-input"
            value={inputTicker}
            onChange={(val) => setInputTicker(val.toUpperCase())}
            placeholder="Search stock (e.g., RELIANCE, NHPC)"
          />
        </div>
        <Button type="button" onClick={() => submitSymbol()}>
          Load Chart
        </Button>

        {quickPicks.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 ml-auto">
            <span className="text-xs text-muted-foreground">Top Picks:</span>
            {quickPicks.map((p) => (
              <button
                key={p.ticker}
                type="button"
                onClick={() => submitSymbol(p.ticker)}
                className={`rounded-md border px-2 py-1 text-xs font-medium transition-colors ${
                  activeSymbol === p.ticker.toUpperCase()
                    ? "bg-accent text-accent-foreground border-primary/50"
                    : "bg-card hover:bg-muted border-border"
                }`}
              >
                {p.ticker}
              </button>
            ))}
          </div>
        )}
      </div>

      <InteractiveStockChart symbol={activeSymbol} height={500} />

      <HelpSection title="How to Read Charts" items={chartsHelp} />
    </div>
  );
}

export default function ChartsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-sm text-muted-foreground">Loading chart workspace…</div>}>
      <ChartsPageInner />
    </Suspense>
  );
}
