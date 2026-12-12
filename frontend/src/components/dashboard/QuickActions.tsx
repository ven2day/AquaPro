"use client";

import { useState } from "react";
import { Card, CardContent } from "@/components/ui/card";
import { Radar, Target, CandlestickChart, Award, FlaskConical, Calculator, Layers } from "lucide-react";
import Link from "next/link";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { iconBadge } from "@/lib/status-colors";

const quickLinks = [
  {
    href: "/predictor",
    label: "Move Predictor",
    description: "5D/10D/20D cash swing AI",
    icon: Radar,
    color: iconBadge("bullish"),
  },
  {
    href: "/universes",
    label: "Sector CSVs",
    description: "15 sectors · 619 stocks",
    icon: Layers,
    color: iconBadge("indigo"),
  },
  {
    href: "/scanner",
    label: "Scan Market",
    description: "Gap, Volume, Breakout",
    icon: Target,
    color: iconBadge("orange"),
  },
  {
    href: "/strategies",
    label: "Strategies",
    description: "S/R, Cyclical patterns",
    icon: Award,
    color: iconBadge("purple"),
  },
  {
    href: "/charts",
    label: "Charts",
    description: "Candlestick charts",
    icon: CandlestickChart,
    color: iconBadge("info"),
  },
  {
    href: "/simulation?tab=backtest",
    label: "1Y Backtest",
    description: "+15d / +30d testing",
    icon: FlaskConical,
    color: iconBadge("caution"),
  },
];

export function QuickActions() {
  const [calcOpen, setCalcOpen] = useState(false);

  return (
    <>
      <Card>
        <CardContent className="p-4">
          <h3 className="text-sm font-semibold mb-3">Quick Actions</h3>
          <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-7 gap-2">
            {quickLinks.map((action) => (
              <Link key={action.href} href={action.href}>
                <div className="p-3 rounded-lg border border-border hover:border-primary/30 hover:bg-accent/30 transition-colors cursor-pointer h-full">
                  <div className={`p-1.5 rounded-lg ${action.color} inline-flex mb-2`}>
                    <action.icon className="h-4 w-4" />
                  </div>
                  <p className="font-medium text-sm">{action.label}</p>
                  <p className="text-xs text-muted-foreground">{action.description}</p>
                </div>
              </Link>
            ))}
            {/* Position Size Calculator - opens dialog */}
            <button
              onClick={() => setCalcOpen(true)}
              className="p-3 rounded-lg border border-border hover:border-primary/30 hover:bg-accent/30 transition-colors cursor-pointer text-left"
            >
              <div className={`p-1.5 rounded-lg ${iconBadge("teal")} inline-flex mb-2`}>
                <Calculator className="h-4 w-4" />
              </div>
              <p className="font-medium text-sm">Position Size</p>
              <p className="text-xs text-muted-foreground">Calculate shares to buy</p>
            </button>
          </div>
        </CardContent>
      </Card>
      <PositionSizeCalculator open={calcOpen} onClose={() => setCalcOpen(false)} />
    </>
  );
}
