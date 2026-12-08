"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { getLearningInsights } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { HelpSection } from "@/components/HelpSection";
import {
  Brain,
  Loader2,
  TrendingUp,
  TrendingDown,
  AlertTriangle,
  CheckCircle2,
  Info,
  RefreshCw,
  Sparkles,
  Target,
  Zap,
  Calendar,
  Award,
  MinusCircle,
  type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";
import { statusColors, splitStatusColor, infoSubtle } from "@/lib/status-colors";
import { errorMessage } from "@/lib/utils";

interface InsightStats {
  count: number;
  wins: number;
  losses: number;
  win_rate: number;
  avg_return: number;
  best: number;
  worst: number;
}

type InsightType = "strength" | "positive" | "neutral" | "caution" | "weakness" | "insufficient";

interface Insight {
  category: "Signal Type" | "Confidence Level" | "Strategy" | "Seasonality" | "Ticker" | "Indicator" | "Direction";
  name: string;
  description: string;
  stats: InsightStats;
  type: InsightType;
  label: string;
  actionable_tip: string;
}

interface InsightsSummary {
  strength_count: number;
  weakness_count: number;
  key_findings: string[];
}

type LearningInsightsResponse =
  | { ok: false; total_trades: number; message: string; insights: Insight[] }
  | { ok: true; total_trades: number; overall: InsightStats; insights: Insight[]; summary: InsightsSummary };

const insightsHelp = [
  {
    question: "What does Learning Insights analyze?",
    answer:
      "This analyzes your PAST trades (both paper trades and real ones with logged P&L) to surface patterns you wouldn't easily spot yourself.\n\nIt answers questions like:\n  • Which signals actually work for YOUR trades?\n  • Which stocks do you consistently win/lose on?\n  • Are HIGH confidence picks really better than LOW?\n  • Which months does your strategy fail in?\n\nMinimum 3 closed trades needed. More data = better insights.",
  },
  {
    question: "Does the AI train itself?",
    answer:
      "Not exactly. Google Gemini never changes its weights. What happens:\n\n1. You log P&L on trades with 'Teach the agent' checked\n2. The Reflector writes a text reflection — \"This trade failed because...\"\n3. That reflection is stored in BM25 memory\n4. Next time you analyze a similar stock, past reflections are retrieved and added to the prompt\n\nSo the agent 'remembers' via context, not via training.",
  },
  {
    question: "How to use these insights?",
    answer:
      "1. Check the SUMMARY card — key findings pop up first\n2. Look at STRENGTHS — where you have a real edge, trust these\n3. Look at WEAKNESSES — where you lose money, avoid or fade\n4. Each insight has a specific actionable tip\n5. Adjust your Top Picks + Scanner filters based on what works",
  },
  {
    question: "Why is the sample size so important?",
    answer:
      "With 3-5 trades, any pattern could be random chance. You need at least:\n  • 10 trades for a signal-level insight to be meaningful\n  • 20 trades for confidence-level analysis\n  • 30+ trades for seasonal patterns",
  },
];

const categoryIcons: Record<string, LucideIcon> = {
  "Signal Type": Sparkles,
  "Confidence Level": Award,
  Strategy: Target,
  Seasonality: Calendar,
  Ticker: TrendingUp,
  Indicator: Zap,
  Direction: TrendingUp,
};

const typeStyles: Record<string, { bg: string; border: string; text: string; icon: LucideIcon }> = {
  strength: { ...splitStatusColor(statusColors.bullish), border: "border-green-300 dark:border-green-800", icon: CheckCircle2 },
  positive: { ...splitStatusColor(statusColors.bullish), icon: TrendingUp },
  neutral: { ...splitStatusColor(statusColors.neutral), icon: MinusCircle },
  caution: { ...splitStatusColor(statusColors.caution), border: "border-yellow-300 dark:border-yellow-800", icon: AlertTriangle },
  weakness: { ...splitStatusColor(statusColors.bearish), border: "border-red-300 dark:border-red-800", icon: TrendingDown },
  insufficient: { ...splitStatusColor(statusColors.neutral), text: "text-gray-500 dark:text-muted-foreground", icon: Info },
};

function InsightCard({ insight }: { insight: Insight }) {
  const style = typeStyles[insight.type] || typeStyles.neutral;
  const CategoryIcon = categoryIcons[insight.category] || Info;
  const TypeIcon = style.icon;

  return (
    <Card className={`${style.border} ${style.bg}`}>
      <CardContent className="p-4">
        <div className="flex items-start justify-between gap-3 mb-2">
          <div className="flex items-center gap-2">
            <div className={`p-1.5 rounded-lg ${statusColors.surfacePanel}`}>
              <CategoryIcon className="h-4 w-4 text-muted-foreground" />
            </div>
            <div>
              <p className="text-xs text-muted-foreground">{insight.category}</p>
              <p className="font-semibold">{insight.name}</p>
            </div>
          </div>
          <Badge variant="outline" className={`${style.text} ${style.border} text-xs flex items-center gap-1`}>
            <TypeIcon className="h-3 w-3" />
            {insight.label}
          </Badge>
        </div>

        <p className="text-sm text-muted-foreground mb-3">{insight.description}</p>

        <div className="grid grid-cols-4 gap-2 mb-3">
          <div className="text-center p-2 rounded bg-white/50 dark:bg-black/20">
            <p className="text-[10px] text-muted-foreground uppercase">Trades</p>
            <p className="font-semibold text-sm">{insight.stats.count}</p>
          </div>
          <div className="text-center p-2 rounded bg-white/50 dark:bg-black/20">
            <p className="text-[10px] text-muted-foreground uppercase">Win Rate</p>
            <p className={`font-semibold text-sm ${insight.stats.win_rate >= 55 ? "text-green-700" : insight.stats.win_rate < 45 ? "text-red-700" : ""}`}>
              {insight.stats.win_rate}%
            </p>
          </div>
          <div className="text-center p-2 rounded bg-white/50 dark:bg-black/20">
            <p className="text-[10px] text-muted-foreground uppercase">Avg</p>
            <p className={`font-semibold text-sm ${insight.stats.avg_return >= 0 ? "text-green-700" : "text-red-700"}`}>
              {insight.stats.avg_return >= 0 ? "+" : ""}{insight.stats.avg_return}%
            </p>
          </div>
          <div className="text-center p-2 rounded bg-white/50 dark:bg-black/20">
            <p className="text-[10px] text-muted-foreground uppercase">Best / Worst</p>
            <p className="font-semibold text-xs">
              <span className="text-green-700">+{insight.stats.best}%</span>
              {" / "}
              <span className="text-red-700">{insight.stats.worst}%</span>
            </p>
          </div>
        </div>

        <div className={`p-3 rounded-lg ${style.bg} border ${style.border} text-sm`}>
          <div className="flex items-start gap-2">
            <Brain className={`h-4 w-4 mt-0.5 flex-shrink-0 ${style.text}`} />
            <p className={`${style.text} leading-relaxed`}>{insight.actionable_tip}</p>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

export function LearningInsightsPanel() {
  const [data, setData] = useState<LearningInsightsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState("strengths");

  const load = async () => {
    setLoading(true);
    try {
      const result = (await getLearningInsights()) as LearningInsightsResponse;
      setData(result);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to load insights"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  if (loading) {
    return (
      <div className="py-16 text-center">
        <Loader2 className="h-8 w-8 animate-spin mx-auto text-muted-foreground" />
        <p className="text-sm text-muted-foreground mt-3">Analyzing your trade history...</p>
      </div>
    );
  }

  if (!data?.ok) {
    return (
      <div className="space-y-5">
        <div>
          <h2 className="text-lg font-semibold flex items-center gap-2">
            <Brain className="h-5 w-5" /> Learning Insights
          </h2>
          <p className="text-sm text-muted-foreground">Pattern analysis of your trading history</p>
        </div>

        <Card className={infoSubtle()}>
          <CardContent className="p-8 text-center">
            <Info className="h-8 w-8 mx-auto text-blue-600 mb-3" />
            <p className="text-sm font-medium mb-2">{data?.message || "Need more trade data"}</p>
            <p className="text-xs text-muted-foreground mb-4">
              You have {data?.total_trades || 0} closed trades so far. Aim for 10-20 to start seeing reliable patterns.
            </p>
            <div className="flex gap-2 justify-center flex-wrap">
              <Link href="/recommendations">
                <Button variant="outline" size="sm">Open Top Picks</Button>
              </Link>
              <Link href="/simulation">
                <Button variant="outline" size="sm">View Paper Trades</Button>
              </Link>
              <Link href="/analysis?tab=history">
                <Button variant="outline" size="sm">Log P&amp;L</Button>
              </Link>
            </div>
          </CardContent>
        </Card>

        <HelpSection title="About Learning Insights" items={insightsHelp} />
      </div>
    );
  }

  const strengths = data.insights.filter((i) => i.type === "strength" || i.type === "positive");
  const weaknesses = data.insights.filter((i) => i.type === "weakness" || i.type === "caution");
  const neutral = data.insights.filter((i) => i.type === "neutral");

  return (
    <div className="space-y-5">
      <div className="flex items-start justify-between">
        <div>
          <h2 className="text-lg font-semibold flex items-center gap-2">
            <Brain className="h-5 w-5" /> Learning Insights
          </h2>
          <p className="text-sm text-muted-foreground">
            Pattern analysis of your {data.total_trades} closed trades
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={load}>
          <RefreshCw className="h-3 w-3 mr-1" />
          Refresh
        </Button>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <Card>
          <CardContent className="p-3 text-center">
            <p className="text-xs text-muted-foreground">Total Trades</p>
            <p className="text-2xl font-bold">{data.total_trades}</p>
          </CardContent>
        </Card>
        <Card className={data.overall.win_rate >= 55 ? "border-green-200" : data.overall.win_rate < 45 ? "border-red-200" : ""}>
          <CardContent className="p-3 text-center">
            <p className="text-xs text-muted-foreground">Win Rate</p>
            <p className={`text-2xl font-bold ${data.overall.win_rate >= 55 ? "text-green-600" : data.overall.win_rate < 45 ? "text-red-600" : ""}`}>
              {data.overall.win_rate}%
            </p>
            <p className="text-xs text-muted-foreground">{data.overall.wins}W / {data.overall.losses}L</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3 text-center">
            <p className="text-xs text-muted-foreground">Avg Return</p>
            <p className={`text-2xl font-bold ${data.overall.avg_return >= 0 ? "text-green-600" : "text-red-600"}`}>
              {data.overall.avg_return >= 0 ? "+" : ""}{data.overall.avg_return}%
            </p>
          </CardContent>
        </Card>
        <Card className="border-green-200">
          <CardContent className="p-3 text-center">
            <p className="text-xs text-muted-foreground">Strengths Found</p>
            <p className="text-2xl font-bold text-green-600">{data.summary.strength_count}</p>
          </CardContent>
        </Card>
        <Card className="border-red-200">
          <CardContent className="p-3 text-center">
            <p className="text-xs text-muted-foreground">Weaknesses</p>
            <p className="text-2xl font-bold text-red-600">{data.summary.weakness_count}</p>
          </CardContent>
        </Card>
      </div>

      {data.summary.key_findings.length > 0 && (
        <Card className={infoSubtle()}>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-blue-600" /> Key Findings
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {data.summary.key_findings.map((f: string, i: number) => (
              <div key={i} className="flex items-start gap-2 text-sm">
                <span className="text-blue-600 mt-0.5">•</span>
                <span>{f}</span>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="strengths">
            <CheckCircle2 className="h-3 w-3 mr-1 text-green-600" />
            Strengths ({strengths.length})
          </TabsTrigger>
          <TabsTrigger value="weaknesses">
            <AlertTriangle className="h-3 w-3 mr-1 text-red-600" />
            Weaknesses ({weaknesses.length})
          </TabsTrigger>
          <TabsTrigger value="neutral">
            <MinusCircle className="h-3 w-3 mr-1" />
            Neutral ({neutral.length})
          </TabsTrigger>
          <TabsTrigger value="all">All ({data.insights.length})</TabsTrigger>
        </TabsList>

        <TabsContent value="strengths" className="space-y-3 mt-4">
          {strengths.length === 0 ? (
            <Card><CardContent className="p-8 text-center text-muted-foreground text-sm">No clear strengths yet. Keep trading to build up patterns.</CardContent></Card>
          ) : (
            strengths.map((i, idx) => <InsightCard key={idx} insight={i} />)
          )}
        </TabsContent>

        <TabsContent value="weaknesses" className="space-y-3 mt-4">
          {weaknesses.length === 0 ? (
            <Card><CardContent className="p-8 text-center text-muted-foreground text-sm">No clear weaknesses detected! Good job — keep going.</CardContent></Card>
          ) : (
            weaknesses.map((i, idx) => <InsightCard key={idx} insight={i} />)
          )}
        </TabsContent>

        <TabsContent value="neutral" className="space-y-3 mt-4">
          {neutral.map((i, idx) => <InsightCard key={idx} insight={i} />)}
        </TabsContent>

        <TabsContent value="all" className="space-y-3 mt-4">
          {data.insights.map((i, idx) => <InsightCard key={idx} insight={i} />)}
        </TabsContent>
      </Tabs>

      <HelpSection title="About Learning Insights" items={insightsHelp} />
    </div>
  );
}
