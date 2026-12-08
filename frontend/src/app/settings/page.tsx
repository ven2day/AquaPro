"use client";

import { useEffect, useState } from "react";
import { getConfig } from "@/lib/api";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { LLMSettings } from "@/components/settings/LLMSettings";
import { AIOpsPanel } from "@/components/settings/AIOpsPanel";
import { ThemeToggle } from "@/components/theme/ThemeToggle";
import { statusColors } from "@/lib/status-colors";

// GET /api/config → backend/app.py get_config(): a whitelisted slice of DEFAULT_CONFIG.
// The money limits are read with `?.` below, so they're typed nullable.
interface SystemConfig {
  llm_provider: string;
  deep_think_llm: string;
  quick_think_llm: string;
  market: string;
  default_exchange: string;
  trading_style: string;
  max_debate_rounds: number;
  max_risk_discuss_rounds: number;
  dry_run: boolean;
  order_execution_enabled: boolean;
  max_position_value: number | null;
  max_loss_per_trade: number | null;
  max_daily_loss: number | null;
  max_open_positions: number;
}

export default function SettingsPage() {
  const [config, setConfig] = useState<SystemConfig | null>(null);

  useEffect(() => {
    getConfig().then((data) => setConfig(data as SystemConfig)).catch(() => {});
  }, []);

  if (!config) {
    return <div className="p-6"><p className="text-muted-foreground">Loading settings...</p></div>;
  }

  const sections = [
    {
      title: "LLM Configuration",
      items: [
        { label: "Provider", value: config.llm_provider, badge: true },
        { label: "Deep Think Model", value: config.deep_think_llm },
        { label: "Quick Think Model", value: config.quick_think_llm },
      ],
    },
    {
      title: "Market Settings",
      items: [
        { label: "Market", value: config.market, badge: true },
        { label: "Exchange", value: config.default_exchange },
        { label: "Trading Style", value: config.trading_style, badge: true },
      ],
    },
    {
      title: "Analysis Settings",
      items: [
        { label: "Max Debate Rounds", value: config.max_debate_rounds },
        { label: "Max Risk Discussion Rounds", value: config.max_risk_discuss_rounds },
      ],
    },
    {
      title: "Safety & Risk",
      items: [
        { label: "Dry Run", value: config.dry_run ? "Enabled" : "Disabled", badge: true },
        { label: "Order Execution", value: config.order_execution_enabled ? "Enabled" : "Disabled", badge: true },
        { label: "Max Position Value", value: `₹${config.max_position_value?.toLocaleString()}` },
        { label: "Max Loss Per Trade", value: `₹${config.max_loss_per_trade?.toLocaleString()}` },
        { label: "Max Daily Loss", value: `₹${config.max_daily_loss?.toLocaleString()}` },
        { label: "Max Open Positions", value: config.max_open_positions },
      ],
    },
  ];

  return (
    <div className="p-4 sm:p-6 space-y-6 max-w-7xl mx-auto">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Settings</h1>
        <p className="text-sm text-muted-foreground">Manage your Google Gemini API key, model selection, and system configuration</p>
      </div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-lg">Appearance</CardTitle>
          <CardDescription>Choose light, dark, or system theme. Preference is saved automatically.</CardDescription>
        </CardHeader>
        <CardContent>
          <ThemeToggle />
        </CardContent>
      </Card>

      {/* Unified Models & Keys — provider chips + inline keys + set-default */}
      <LLMSettings />

      {/* AI Ops — Per-call cost ledger & $30 USD spending limit */}
      <AIOpsPanel />

      <div>
        <h2 className="text-lg font-semibold">System Configuration</h2>
        <p className="text-xs text-muted-foreground">Runtime settings loaded from default_config.py</p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {sections.map((section) => (
          <Card key={section.title}>
            <CardHeader className="pb-3">
              <CardTitle className="text-lg">{section.title}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              {section.items.map((item) => (
                <div key={item.label} className="flex items-center justify-between">
                  <span className="text-sm text-muted-foreground">{item.label}</span>
                  {item.badge ? (
                    <Badge variant="outline">{String(item.value)}</Badge>
                  ) : (
                    <span className="text-sm font-medium font-sans">{String(item.value)}</span>
                  )}
                </div>
              ))}
            </CardContent>
          </Card>
        ))}
      </div>

      {/* API Cost Guide (Google Gemini Only) */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-lg">Google Gemini API Cost Guide</CardTitle>
          <CardDescription>
            Official Google AI Studio token rates (USD per 1M tokens) converted at ~₹85/USD for a typical 15–17 call multi-agent run
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Each AI analysis runs ~15–17 Google Gemini calls: <strong>Quick Think</strong> handles fast analyst/summary steps (~13–15 calls, default <code className="text-xs font-mono bg-muted px-1 py-0.5 rounded">gemini-3.5-flash-lite</code>) and <strong>Deep Think</strong> handles final synthesis &amp; decisions (~2 calls, default <code className="text-xs font-mono bg-muted px-1 py-0.5 rounded">gemini-3.8-flash</code>).
          </p>

          <div className="overflow-x-auto">
            <table className="w-full text-sm tabular-nums">
              <thead>
                <tr className="border-b">
                  <th className="text-left py-2">Google Gemini Model Setup</th>
                  <th className="text-right py-2">Input Cost</th>
                  <th className="text-right py-2">Output Cost</th>
                  <th className="text-right py-2">Per Analysis</th>
                  <th className="text-right py-2">Speed</th>
                </tr>
              </thead>
              <tbody className="text-muted-foreground">
                <tr className="border-b">
                  <td className="py-2 font-medium text-foreground">AI Studio Free Tier (Flash / Flash-Lite)</td>
                  <td className="text-right">Free (rate-limited)</td>
                  <td className="text-right">Free (rate-limited)</td>
                  <td className="text-right font-medium text-emerald-600 dark:text-emerald-400">₹0</td>
                  <td className="text-right">1–2 min (RPM cap)</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2 font-medium text-foreground">Gemini 3.5 Flash-Lite + 3.8 Flash (default)</td>
                  <td className="text-right">$0.75/M</td>
                  <td className="text-right">$3.75/M–$4.50/M</td>
                  <td className="text-right font-medium text-emerald-600 dark:text-emerald-400">~₹12–18</td>
                  <td className="text-right">1–2 min</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2">Gemini 3.5 / 3.8 Flash (all agents, fast balanced)</td>
                  <td className="text-right">$0.75/M</td>
                  <td className="text-right">$3.75/M</td>
                  <td className="text-right font-medium text-emerald-600 dark:text-emerald-400">~₹10–16</td>
                  <td className="text-right">1–2 min</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2">Gemini 3.5 Flash-Lite + Gemini 4 Neon (deep)</td>
                  <td className="text-right">$0.75/M + $1.25/M</td>
                  <td className="text-right">$4.50/M + $5.00/M</td>
                  <td className="text-right">~₹15–22</td>
                  <td className="text-right">1–3 min</td>
                </tr>
                <tr className="border-b">
                  <td className="py-2">Gemma 4 31B (`gemma-4-31b-it`, lightweight)</td>
                  <td className="text-right">Free / Low Tier</td>
                  <td className="text-right">Free / Low Tier</td>
                  <td className="text-right font-medium text-emerald-600 dark:text-emerald-400">₹0–2</td>
                  <td className="text-right">1–2 min</td>
                </tr>
                <tr>
                  <td className="py-2">Gemini 2.5 Flash-Lite / Flash (legacy keys only)</td>
                  <td className="text-right">$0.10/M–$0.30/M</td>
                  <td className="text-right">$0.40/M–$2.50/M</td>
                  <td className="text-right">~₹1–9</td>
                  <td className="text-right">1–2 min</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className={`p-3 rounded-lg ${statusColors.bullish}`}>
              <p className="text-xs font-medium">FREE Features (no LLM cost)</p>
              <ul className="text-xs mt-1 space-y-0.5 opacity-90">
                <li>20+ Technicals &amp; 8-Layer Guard</li>
                <li>Support/Resistance &amp; Pivot Points</li>
                <li>Monthly Seasonality &amp; Sector Rotation</li>
                <li>Market Scanner (Gap/Volume/Breakout)</li>
                <li>DhanHQ v2 Data APIs &amp; CAS Feed</li>
                <li>Paper Trading Floor &amp; Charts</li>
              </ul>
            </div>
            <div className={`p-3 rounded-lg ${statusColors.caution}`}>
              <p className="text-xs font-medium">Gemini AI Features</p>
              <ul className="text-xs mt-1 space-y-0.5 opacity-90">
                <li>AI Analysis (~₹12–20 default, ~₹1–2 Flash-Lite, ₹0 Free Tier)</li>
                <li>AI Backtest (~₹12–20 per backtest date)</li>
              </ul>
            </div>
            <div className={`p-3 rounded-lg ${statusColors.info}`}>
              <p className="text-xs font-medium">How to Optimize Gemini Cost</p>
              <p className="text-xs mt-1 opacity-90">
                Switch <strong>Deep Think</strong> &amp; <strong>Quick Think</strong> models above in <strong>Models &amp; Keys</strong> (or update <code className="bg-blue-100 dark:bg-blue-900/50 px-1 rounded">GOOGLE_API_KEY</code> in <code className="bg-blue-100 dark:bg-blue-900/50 px-1 rounded">.env</code>). Using <code className="bg-blue-100 dark:bg-blue-900/50 px-1 rounded">gemini-3.5-flash-lite</code> + <code className="bg-blue-100 dark:bg-blue-900/50 px-1 rounded">gemini-3.8-flash</code> works on current Google AI Studio keys.
              </p>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
