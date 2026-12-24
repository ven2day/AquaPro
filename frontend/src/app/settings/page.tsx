"use client";

import { useEffect, useState } from "react";
import { getConfig } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { LLMSettings } from "@/components/settings/LLMSettings";
import { AIOpsPanel } from "@/components/settings/AIOpsPanel";
import { BrokerAndAlertsSettings } from "@/components/settings/BrokerAndAlertsSettings";
import { ChevronDown, ShieldCheck } from "lucide-react";

// GET /api/config → backend/app.py get_config(): a whitelisted slice of DEFAULT_CONFIG.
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
  const [showCostGuide, setShowCostGuide] = useState(false);

  useEffect(() => {
    getConfig().then((data) => setConfig(data as SystemConfig)).catch(() => {});
  }, []);

  if (!config) {
    return (
      <div className="p-3.5 max-w-[1720px] mx-auto">
        <p className="text-xs font-mono text-muted-foreground">Loading settings...</p>
      </div>
    );
  }

  const runtimeItems: Array<{ label: string; value: string | number; badge?: boolean }> = [
    { label: "Market / Exchange", value: `${config.market.toUpperCase()} · ${config.default_exchange}` },
    { label: "Trading Style", value: config.trading_style, badge: true },
    { label: "Dry Run", value: config.dry_run ? "Enabled" : "Disabled", badge: true },
    { label: "Order Execution", value: config.order_execution_enabled ? "Enabled" : "Disabled", badge: true },
    { label: "Debate / Risk Rounds", value: `${config.max_debate_rounds} / ${config.max_risk_discuss_rounds}` },
    { label: "Max Open Positions", value: config.max_open_positions },
    { label: "Max Position Value", value: `₹${config.max_position_value?.toLocaleString() ?? "—"}` },
    { label: "Max Loss / Trade", value: `₹${config.max_loss_per_trade?.toLocaleString() ?? "—"}` },
    { label: "Max Daily Loss", value: `₹${config.max_daily_loss?.toLocaleString() ?? "—"}` },
  ];

  return (
    <div className="p-2.5 sm:p-3.5 space-y-2.5 max-w-[1720px] mx-auto">
      {/* Compact Terminal Header */}
      <div className="rounded-md border border-border/80 bg-card/95 px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-primary shrink-0" />
          <h1 className="text-sm font-bold uppercase tracking-wider font-mono">
            System Settings &amp; AI Ops
          </h1>
        </div>
        <span className="text-[10px] font-mono text-muted-foreground hidden md:inline">
          LLM keys · AI budget ledger · broker setup · guardrails
        </span>
      </div>

      {/* Top Row: Models & Keys (left) + Runtime Configuration (right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-2.5 items-stretch">
        <div className="lg:col-span-7">
          <LLMSettings />
        </div>

        <Card className="lg:col-span-5 h-full">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="text-base flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-primary" />
                Runtime Guardrails
              </CardTitle>
              <span className="text-[11px] font-mono text-muted-foreground">default_config.py</span>
            </div>
          </CardHeader>
          <CardContent className="pt-0">
            <div className="divide-y divide-border/50">
              {runtimeItems.map((item) => (
                <div key={item.label} className="flex items-center justify-between gap-2 py-1.5 text-xs">
                  <span className="text-muted-foreground">{item.label}</span>
                  {item.badge ? (
                    <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                      {String(item.value)}
                    </Badge>
                  ) : (
                    <span className="font-medium tabular-nums">{String(item.value)}</span>
                  )}
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Broker & Notification Integrations (Kite OAuth + Telegram) */}
      <BrokerAndAlertsSettings />

      {/* AI Ops — Per-call cost ledger & USD spending cap */}
      <AIOpsPanel />

      {/* Collapsible Gemini API Cost Reference */}
      <Card>
        <button
          type="button"
          onClick={() => setShowCostGuide((v) => !v)}
          className="w-full flex items-center justify-between gap-3 px-3 py-2 text-left hover:bg-muted/20 transition-colors rounded-md"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5">
            <span className="text-sm font-semibold">Gemini API Cost Reference</span>
            <span className="text-xs text-muted-foreground">
              Scanners, Top Picks &amp; Charts cost ₹0 · AI Analysis (~15–17 calls) runs ~₹0–₹20
            </span>
          </div>
          <ChevronDown
            className={`h-4 w-4 text-muted-foreground shrink-0 transition-transform ${showCostGuide ? "rotate-180" : ""}`}
          />
        </button>

        {showCostGuide && (
          <CardContent className="pt-0 pb-3 border-t border-border/60">
            <div className="overflow-x-auto pt-2.5">
              <table className="w-full text-xs tabular-nums">
                <thead>
                  <tr className="border-b text-muted-foreground">
                    <th className="text-left py-1.5 font-medium">Model Setup</th>
                    <th className="text-right py-1.5 font-medium">Input / 1M</th>
                    <th className="text-right py-1.5 font-medium">Output / 1M</th>
                    <th className="text-right py-1.5 font-medium">Per Analysis</th>
                    <th className="text-right py-1.5 font-medium">Speed</th>
                  </tr>
                </thead>
                <tbody className="text-muted-foreground">
                  <tr className="border-b border-border/50">
                    <td className="py-1.5 font-medium text-foreground">AI Studio Free Tier (Flash / Flash-Lite)</td>
                    <td className="text-right">Free</td>
                    <td className="text-right">Free</td>
                    <td className="text-right font-medium text-emerald-600 dark:text-emerald-400">₹0</td>
                    <td className="text-right">1–2 min (RPM cap)</td>
                  </tr>
                  <tr className="border-b border-border/50">
                    <td className="py-1.5 font-medium text-foreground">Gemini 3.5 Flash-Lite + 3.8 Flash (default)</td>
                    <td className="text-right">$0.75</td>
                    <td className="text-right">$3.75–$4.50</td>
                    <td className="text-right font-medium text-emerald-600 dark:text-emerald-400">~₹12–18</td>
                    <td className="text-right">1–2 min</td>
                  </tr>
                  <tr className="border-b border-border/50">
                    <td className="py-1.5">Gemini 3.5 / 3.8 Flash (all agents)</td>
                    <td className="text-right">$0.75</td>
                    <td className="text-right">$3.75</td>
                    <td className="text-right font-medium text-emerald-600 dark:text-emerald-400">~₹10–16</td>
                    <td className="text-right">1–2 min</td>
                  </tr>
                  <tr className="border-b border-border/50">
                    <td className="py-1.5">Gemini 3.5 Flash-Lite + Gemini 4 Neon (deep)</td>
                    <td className="text-right">$0.75 / $1.25</td>
                    <td className="text-right">$4.50 / $5.00</td>
                    <td className="text-right">~₹15–22</td>
                    <td className="text-right">1–3 min</td>
                  </tr>
                  <tr className="border-b border-border/50">
                    <td className="py-1.5">Gemma 4 31B (<code className="font-mono">gemma-4-31b-it</code>)</td>
                    <td className="text-right">Free / Low</td>
                    <td className="text-right">Free / Low</td>
                    <td className="text-right font-medium text-emerald-600 dark:text-emerald-400">₹0–2</td>
                    <td className="text-right">1–2 min</td>
                  </tr>
                  <tr>
                    <td className="py-1.5">Gemini 2.5 Flash-Lite / Flash (legacy)</td>
                    <td className="text-right">$0.10–$0.30</td>
                    <td className="text-right">$0.40–$2.50</td>
                    <td className="text-right">~₹1–9</td>
                    <td className="text-right">1–2 min</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </CardContent>
        )}
      </Card>
    </div>
  );
}
