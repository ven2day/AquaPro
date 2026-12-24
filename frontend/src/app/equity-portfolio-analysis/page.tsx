"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  authDhanTotp,
  executePendingKiteAutoSell,
  getAquaProPortfolioProtection,
  getAquaProSavings,
  getDhanStatus,
  getEquityPortfolioReviewHistory,
  getKiteLoginUrl,
  getKiteStatus,
  getLatestEquityPortfolioReview,
  getPositions,
  getTelegramStatus,
  refreshPortfolioLive,
  runEquityPortfolioReview,
  sendLatestEquityPortfolioReviewTelegram,
  sweepAquaProSavings,
  syncDhanPositions,
  syncKitePositions,
} from "@/lib/api";
import { PositionsPanel, type PositionsView } from "@/components/portfolio/PositionsPanel";
import { AutoSellPanel } from "@/components/dhan/AutoSellPanel";
import { DhanBrokerHubPanel } from "@/components/dhan/DhanBrokerHubPanel";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  ExternalLink,
  Loader2,
  PieChart,
  PiggyBank,
  RefreshCw,
  Send,
  Settings,
  ShieldCheck,
  TrendingDown,
  TrendingUp,
  Wallet,
} from "lucide-react";
import { statusColors } from "@/lib/status-colors";
import { HelpSection } from "@/components/HelpSection";

const equityHelp = [
  {
    question: "Why do Kite portfolio prices still update even if Kite isn't signed in today?",
    answer: "Your Kite share quantities stay stored locally and AquaPro automatically updates live market prices and P&L every 60s during market hours. Use Connect Kite (1-Click) only when you buy/sell shares and want quantity changes pulled from Zerodha.",
  },
  {
    question: "How does Auto-Sell work for Dhan and Zerodha Kite?",
    answer: "Open the Auto-Sell Rules tab right below to configure rules (ALL, % of Remaining, or Fixed shares) for Dhan (unattended via TOTP+PIN) and Zerodha Kite (365-day GTT triggers or DAY orders triggered on login).",
  },
  {
    question: "What does Run Review do?",
    answer: "It evaluates your live holdings for sector concentration, 8-layer capital guardrails, 10-day swing forecast alignment, and BUY/HOLD/TRIM/EXIT flags, saving a snapshot without placing any trades.",
  },
];

type DhanStatus = {
  configured: boolean;
  has_token?: boolean;
  token_active: boolean;
  can_auto_refresh?: boolean;
  token_error?: string;
  masked_client_id?: string;
  token_updated_at?: string;
  auth_mode?: string;
};

type KiteStatus = {
  configured: boolean;
  has_api_key?: boolean;
  has_api_secret?: boolean;
  has_client_id?: boolean;
  has_token?: boolean;
  token_active: boolean;
  token_error?: string;
  masked_api_key?: string;
  masked_client_id?: string;
  user_name?: string;
  token_date?: string;
  token_updated_at?: string;
  read_only?: boolean;
};

type TelegramStatus = {
  configured: boolean;
  enabled: boolean;
  masked_bot_token?: string | null;
  masked_chat_id?: string | null;
};

type Holding = {
  tradingsymbol: string;
  exchange?: string;
  sector?: string;
  quantity?: number;
  average_price?: number;
  last_price?: number;
  current_value?: number;
  pnl?: number;
  pnl_pct?: number;
  allocation_pct?: number;
  action?: string;
  reasons?: string[];
  early_warnings?: string[];
  swing_forecast?: {
    forecast_bias?: string;
    prob_up_10d?: number;
    hmm_state?: string;
  } | null;
};

type SectorAllocation = {
  sector: string;
  value: number;
  allocation_pct: number;
  holdings: string[];
};

type Review = {
  review_id: string;
  review_date: string;
  holdings: Holding[];
  summary: {
    total_holdings?: number;
    total_invested?: number;
    total_current?: number;
    total_pnl?: number;
    total_pnl_pct?: number;
    total_day_pnl?: number;
    day_pnl_pct?: number;
    sector_allocation?: SectorAllocation[];
    top_winners?: Holding[];
    top_losers?: Holding[];
  };
  insights: {
    portfolio_status?: string;
    plain_summary?: string;
    high_risk_holdings?: Array<{
      tradingsymbol: string;
      action: string;
      pnl_pct?: number;
      allocation_pct?: number;
      reasons?: string[];
    }>;
    early_warning_holdings?: Array<{
      tradingsymbol: string;
      early_warnings: string[];
      prob_up_10d?: number | null;
      hmm_state?: string | null;
    }>;
    concentration_warnings?: string[];
  };
};

type LatestReviewResponse = {
  found: boolean;
  review: Review | null;
};

type ReviewHistoryResponse = {
  reviews: Review[];
};

type PortfolioEvaluationItem = {
  position: { symbol: string; category?: string; pnl_pct: number };
  decision: { layer: string; action: string; reason?: string; confidence?: number };
};

type PortfolioProtectionPayload = {
  holdings_count?: number;
  market?: { regime?: string };
  evaluations?: PortfolioEvaluationItem[];
};

type SavingsPayload = {
  total_profit_inr?: number;
  total_saved_inr?: number;
  total_reinvested_inr?: number;
  sweep_count?: number;
  entries?: Array<{
    id: number;
    symbol: string;
    realized_profit_inr: number;
    savings_transferred_inr: number;
    trading_reinvested_inr: number;
    notes?: string;
    created_at?: string;
  }>;
};

type PortfolioTab = "holdings" | "autosell" | "brokers" | "guard" | "risk" | "history";

function normalizePortfolioTab(raw: string | null): PortfolioTab {
  if (raw === "autosell" || raw === "auto-sell" || raw === "sell") return "autosell";
  if (raw === "brokers" || raw === "broker" || raw === "auth" || raw === "dhan") return "brokers";
  if (raw === "guard" || raw === "vault" || raw === "savings") return "guard";
  if (raw === "risk" || raw === "sectors") return "risk";
  if (raw === "history") return "history";
  return "holdings";
}

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback;
}

const actionStyles: Record<string, string> = {
  HOLD: statusColors.bullish,
  WATCH: statusColors.info,
  REVIEW: statusColors.caution,
  TRIM_CONSIDER: statusColors.orange,
  EXIT_REVIEW: statusColors.bearish,
};

function money(value: number | null | undefined) {
  const n = Number(value || 0);
  const abs = Math.abs(n).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  return n < 0 ? `-₹${abs}` : `₹${abs}`;
}

function pct(value: number | null | undefined) {
  const n = Number(value || 0);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function pnlClass(value: number | null | undefined) {
  return Number(value || 0) >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400";
}

function formatSyncTime(iso: string | null | undefined) {
  if (!iso) return "Not synced";
  try {
    return new Date(iso).toLocaleString("en-IN", {
      day: "numeric",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

const GUARD_LAYER_LABELS: Record<string, string> = {
  L1_CIRCUIT_BREAKER: "L1 · Circuit Breaker",
  L1_TRADE_CAP: "L1 · Daily Trade Cap",
  L2_NO_TRADE_ZONE: "L2 · Index No-Trade Zone",
  L3_DEEP_BEAR: "L3 · Deep Bear Caution",
  L3_REVERSAL: "L3 · Bear Reversal Watch",
  L4_SECTOR: "L4 · Sector Divergence Guard",
  L5_REVERSAL: "L5 · Early Reversal Trim",
  L6_TARGET: "L6 · Target Zone Profit-Take",
  L6_PROTECT: "L6 · Profit Protection Trail",
  L6_ACCUMULATE: "L6 · Dip Accumulation",
  L6_HOLD: "L6 · Trend Hold",
  L7_STRONG_BUY: "L7 · Strong Buy Confluence",
  L7_STRONG_SELL: "L7 · Strong Sell Risk",
  L8_DEFAULT: "L8 · Standard Guardrail",
};

function formatGuardLayerLabel(layer?: string): string {
  if (!layer) return "Capital Guard";
  if (GUARD_LAYER_LABELS[layer]) return GUARD_LAYER_LABELS[layer];
  return layer
    .replace(/^L(\d+)_/, "L$1 · ")
    .toLowerCase()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function RiskAndSectorsPanel({ review }: { review: Review }) {
  const insights = review?.insights || {};
  const risks = insights.high_risk_holdings || [];
  const earlyWarn = insights.early_warning_holdings || [];
  const warnings = insights.concentration_warnings || [];
  const sectors = review.summary?.sector_allocation || [];

  return (
    <div className="space-y-4">
      <div className="grid lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-amber-500" /> Review Flags &amp; Early Warnings
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {risks.length === 0 && earlyWarn.length === 0 ? (
              <p className="text-sm text-muted-foreground">No urgent holding-level review flags or early warnings.</p>
            ) : (
              <>
                {risks.map((r) => (
                  <div key={r.tradingsymbol} className="rounded-lg border p-3">
                    <div className="flex items-center justify-between gap-2">
                      <Link href={`/technicals?symbol=${encodeURIComponent(r.tradingsymbol)}`} className="font-medium hover:underline">
                        {r.tradingsymbol}
                      </Link>
                      <Badge variant="outline" className={actionStyles[r.action] || statusColors.neutral}>{r.action}</Badge>
                    </div>
                    <p className="text-xs text-muted-foreground mt-1">{(r.reasons || []).join(" ")}</p>
                  </div>
                ))}
                {earlyWarn.map((ew) => (
                  <div key={`ew-${ew.tradingsymbol}`} className="rounded-lg border border-rose-500/35 bg-rose-500/5 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <Link href={`/technicals?symbol=${encodeURIComponent(ew.tradingsymbol)}`} className="font-medium hover:underline">
                        {ew.tradingsymbol}
                      </Link>
                      <span className="text-xs font-mono text-rose-700 dark:text-rose-300">
                        {ew.prob_up_10d != null ? `10D Up ${ew.prob_up_10d}%` : ""}
                        {ew.hmm_state ? ` · ${ew.hmm_state}` : ""}
                      </span>
                    </div>
                    <p className="text-xs text-rose-700 dark:text-rose-300 mt-1">{ew.early_warnings.join(" · ")}</p>
                  </div>
                ))}
              </>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base flex items-center gap-2">
              <PieChart className="h-4 w-4 text-primary" /> Concentration Alerts
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {warnings.length === 0 ? (
              <p className="text-sm text-muted-foreground">Portfolio sizing is well diversified — no concentration warnings.</p>
            ) : (
              warnings.map((w: string) => (
                <div key={w} className="rounded-lg border border-amber-500/35 bg-amber-500/5 p-3 text-sm">
                  {w}
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </div>

      {sectors.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Sector Exposure Breakdown</CardTitle>
          </CardHeader>
          <CardContent className="p-0 overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Sector</TableHead>
                  <TableHead className="text-right">Value</TableHead>
                  <TableHead className="text-right">Allocation</TableHead>
                  <TableHead>Holdings</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {sectors.map((s) => (
                  <TableRow key={s.sector}>
                    <TableCell className="font-medium">{s.sector}</TableCell>
                    <TableCell className="text-right font-mono">{money(s.value)}</TableCell>
                    <TableCell className="text-right font-mono">{Number(s.allocation_pct || 0).toFixed(1)}%</TableCell>
                    <TableCell className="text-xs text-muted-foreground">{(s.holdings || []).join(", ")}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function PortfolioGuardVaultPanel({
  portfolioEval,
  savings,
  sweepSymbol,
  setSweepSymbol,
  sweepProfit,
  setSweepProfit,
  sweeping,
  onSweep,
}: {
  portfolioEval: PortfolioProtectionPayload | null;
  savings: SavingsPayload | null;
  sweepSymbol: string;
  setSweepSymbol: (v: string) => void;
  sweepProfit: string;
  setSweepProfit: (v: string) => void;
  sweeping: boolean;
  onSweep: () => void;
}) {
  return (
    <div className="grid lg:grid-cols-12 gap-4">
      <Card className="lg:col-span-7">
        <CardHeader className="pb-3">
          <CardTitle className="text-base flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-2">
              <Activity className="h-4 w-4 text-cyan-500" />
              Portfolio 8-Layer Capital Guard ({portfolioEval?.holdings_count ?? 0} active)
            </span>
            {portfolioEval?.market?.regime && (
              <Badge variant="outline" className="text-xs font-mono">
                Regime: {portfolioEval.market.regime}
              </Badge>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {!portfolioEval || !portfolioEval.evaluations || portfolioEval.evaluations.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No active positions found. Sync Dhan or Kite holdings (or add manual positions) to evaluate L1–L8 guardrails.
            </p>
          ) : (
            <div className="space-y-2 text-sm">
              {portfolioEval.evaluations.map((item) => (
                <div key={item.position.symbol} className="flex flex-col gap-1 p-2.5 rounded-lg border">
                  <div className="flex flex-wrap justify-between items-center gap-2">
                    <div>
                      <Link
                        href={`/technicals?symbol=${encodeURIComponent(item.position.symbol)}`}
                        className="font-semibold hover:underline"
                      >
                        {item.position.symbol}
                      </Link>{" "}
                      <span className="text-xs text-muted-foreground">({item.position.category})</span> —{" "}
                      <span className={`font-mono ${pnlClass(item.position.pnl_pct)}`}>
                        {pct(item.position.pnl_pct)}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" title={item.decision.layer}>
                        {formatGuardLayerLabel(item.decision.layer)}
                      </Badge>
                      <Badge>{item.decision.action}</Badge>
                    </div>
                  </div>
                  {item.decision.reason && (
                    <p className="text-xs text-muted-foreground">{item.decision.reason}</p>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Card className="lg:col-span-5">
        <CardHeader className="pb-3">
          <CardTitle className="text-base flex items-center gap-2">
            <PiggyBank className="h-4 w-4 text-emerald-500" />
            50/50 Profit-to-Savings Vault
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          <div className="grid grid-cols-2 gap-3">
            <div className="rounded-lg border p-3 bg-muted/30">
              <div className="text-xs text-muted-foreground">Total Protected Savings</div>
              <div className="text-xl font-bold text-emerald-600 dark:text-emerald-400">
                ₹{(savings?.total_saved_inr ?? 0).toLocaleString("en-IN")}
              </div>
            </div>
            <div className="rounded-lg border p-3 bg-muted/30">
              <div className="text-xs text-muted-foreground">Reinvested Capital</div>
              <div className="text-xl font-bold font-mono">
                ₹{(savings?.total_reinvested_inr ?? 0).toLocaleString("en-IN")}
              </div>
              <div className="text-[11px] text-muted-foreground">{savings?.sweep_count ?? 0} sweeps</div>
            </div>
          </div>

          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">
              Record realized profit to lock 50% into protected savings and return 50% to trading capital.
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <Input
                placeholder="Symbol"
                value={sweepSymbol}
                onChange={(e) => setSweepSymbol(e.target.value.toUpperCase())}
              />
              <Input
                type="number"
                placeholder="Profit ₹"
                value={sweepProfit}
                onChange={(e) => setSweepProfit(e.target.value)}
              />
              <Button variant="secondary" onClick={onSweep} disabled={sweeping}>
                {sweeping ? <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" /> : null}
                Sweep 50%
              </Button>
            </div>
          </div>

          {savings?.entries && savings.entries.length > 0 && (
            <div className="space-y-1.5 border-t pt-3">
              <div className="text-xs font-semibold text-muted-foreground">Recent Sweeps</div>
              {savings.entries.slice(0, 5).map((entry) => (
                <div key={entry.id} className="flex items-center justify-between text-xs border rounded px-2.5 py-1.5">
                  <span className="font-mono font-semibold">{entry.symbol}</span>
                  <span className="text-muted-foreground">
                    Profit ₹{entry.realized_profit_inr.toLocaleString("en-IN")} → Saved{" "}
                    <b className="text-emerald-600 dark:text-emerald-400">
                      ₹{entry.savings_transferred_inr.toLocaleString("en-IN")}
                    </b>
                  </span>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function EquityPortfolioAnalysisContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const urlTab = searchParams.get("tab");
  const [manualTab, setManualTab] = useState<PortfolioTab | null>(
    urlTab ? normalizePortfolioTab(urlTab) : null,
  );
  const [trackedUrlTab, setTrackedUrlTab] = useState(urlTab);
  if (urlTab !== trackedUrlTab) {
    setTrackedUrlTab(urlTab);
    setManualTab(urlTab ? normalizePortfolioTab(urlTab) : null);
  }

  const [status, setStatus] = useState<DhanStatus | null>(null);
  const [kiteStatus, setKiteStatus] = useState<KiteStatus | null>(null);
  const [telegramStatus, setTelegramStatus] = useState<TelegramStatus | null>(null);
  const [positionsView, setPositionsView] = useState<PositionsView | null>(null);
  const [latest, setLatest] = useState<LatestReviewResponse | null>(null);
  const [history, setHistory] = useState<Review[]>([]);
  const [portfolioEval, setPortfolioEval] = useState<PortfolioProtectionPayload | null>(null);
  const [savings, setSavings] = useState<SavingsPayload | null>(null);

  const [sweepSymbol, setSweepSymbol] = useState("PORTFOLIO");
  const [sweepProfit, setSweepProfit] = useState("");
  const [sweeping, setSweeping] = useState(false);

  const [loading, setLoading] = useState(true);
  const [runningReview, setRunningReview] = useState(false);
  const [sendingTelegram, setSendingTelegram] = useState(false);
  const [busyBroker, setBusyBroker] = useState<"totp" | "dhan" | "kite" | "kite-oauth" | "live" | null>(null);

  const latestReview = latest?.review || null;
  const activeTab: PortfolioTab = manualTab ?? (urlTab ? normalizePortfolioTab(urlTab) : "holdings");

  const reloadPositionsOnly = useCallback(async () => {
    try {
      const posRes = (await getPositions()) as PositionsView;
      setPositionsView(posRes);
    } catch {
      // silent during background poll
    }
  }, []);

  const loadAll = useCallback(async () => {
    try {
      const pfPromise = getAquaProPortfolioProtection().catch(() => null) as Promise<PortfolioProtectionPayload | null>;
      const svPromise = getAquaProSavings().catch(() => null) as Promise<SavingsPayload | null>;
      const [dhanStatus, kiteStatusRes, telegramStatusRes, latestReviewRes, historyRes, posRes] = await Promise.all([
        getDhanStatus().catch(() => null) as Promise<DhanStatus | null>,
        getKiteStatus().catch(() => null) as Promise<KiteStatus | null>,
        getTelegramStatus().catch(() => null) as Promise<TelegramStatus | null>,
        getLatestEquityPortfolioReview().catch(() => ({ found: false, review: null })),
        getEquityPortfolioReviewHistory(30).catch(() => ({ reviews: [] })),
        getPositions().catch(() => null) as Promise<PositionsView | null>,
      ]);
      setStatus(dhanStatus);
      setKiteStatus(kiteStatusRes);
      setTelegramStatus(telegramStatusRes);
      setLatest(latestReviewRes as LatestReviewResponse);
      setHistory((historyRes as ReviewHistoryResponse).reviews || []);
      if (posRes) setPositionsView(posRes);
      setLoading(false);

      const [pfRes, svRes] = await Promise.all([pfPromise, svPromise]);
      setPortfolioEval(pfRes);
      setSavings(svRes);
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to load portfolio"));
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const kiteResult = searchParams.get("kite");
    const kiteErr = searchParams.get("kite_error");
    const kiteSynced = searchParams.get("kite_synced");
    if (kiteResult === "connected") {
      const cntTxt = kiteSynced ? ` (${kiteSynced} holdings synced automatically)` : " (holdings synced automatically)";
      toast.success(`Zerodha Kite connected${cntTxt}`);
      void executePendingKiteAutoSell().catch(() => {});
      if (typeof window !== "undefined") {
        window.history.replaceState({}, "", window.location.pathname);
      }
    } else if (kiteErr) {
      toast.error(kiteErr);
      if (typeof window !== "undefined") {
        window.history.replaceState({}, "", window.location.pathname);
      }
    }
    void loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Keep live holdings, orders & prices synced automatically while tab is open
  useVisibleInterval(() => {
    void reloadPositionsOnly();
  }, 15_000);

  useEffect(() => {
    const onRefreshed = () => void reloadPositionsOnly();
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleRefreshLivePrices = async () => {
    setBusyBroker("live");
    try {
      const result = (await refreshPortfolioLive()) as {
        prices_updated?: number;
        dhan_synced?: boolean;
        kite_synced?: boolean;
        view?: PositionsView;
      };
      if (result.view) setPositionsView(result.view);
      else await reloadPositionsOnly();
      toast.success(
        `Portfolio updated (${result.prices_updated ?? 0} live prices${result.dhan_synced ? ", Dhan synced" : ""}${result.kite_synced ? ", Kite synced" : ""})`,
      );
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to refresh live prices"));
    } finally {
      setBusyBroker(null);
    }
  };

  const handleSyncDhan = async () => {
    setBusyBroker("dhan");
    try {
      const res = (await syncDhanPositions()) as { synced_count?: number };
      toast.success(`Synced ${res.synced_count ?? 0} Dhan holding(s)`);
      await reloadPositionsOnly();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Dhan sync failed"));
    } finally {
      setBusyBroker(null);
    }
  };

  const handleSyncKite = async () => {
    setBusyBroker("kite");
    try {
      const res = (await syncKitePositions()) as { synced_count?: number };
      toast.success(`Synced ${res.synced_count ?? 0} Kite holding(s)`);
      await reloadPositionsOnly();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Kite sync failed"));
    } finally {
      setBusyBroker(null);
    }
  };

  const connectKiteDirect = async () => {
    setBusyBroker("kite-oauth");
    try {
      const res = (await getKiteLoginUrl()) as { login_url: string };
      window.location.href = res.login_url;
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to open Zerodha Kite login"));
      setBusyBroker(null);
    }
  };

  const refreshDhanViaTotp = async () => {
    setBusyBroker("totp");
    try {
      await authDhanTotp({});
      toast.success("DhanHQ v2 authenticated via PIN + TOTP");
      await loadAll();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to refresh Dhan token via TOTP"));
    } finally {
      setBusyBroker(null);
    }
  };

  const runReview = async () => {
    setRunningReview(true);
    try {
      const review = (await runEquityPortfolioReview()) as Review;
      setLatest({ found: true, review });
      await loadAll();
      toast.success("Portfolio review updated");
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to run portfolio review"));
    } finally {
      setRunningReview(false);
    }
  };

  const sendLatestReview = async () => {
    setSendingTelegram(true);
    try {
      await sendLatestEquityPortfolioReviewTelegram();
      toast.success("Portfolio review sent to Telegram");
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to send review to Telegram"));
    } finally {
      setSendingTelegram(false);
    }
  };

  const handleSweep = async () => {
    const val = Number(sweepProfit);
    if (!val || val <= 0) {
      toast.error("Enter a positive realized profit in ₹");
      return;
    }
    setSweeping(true);
    try {
      await sweepAquaProSavings({
        symbol: sweepSymbol.trim().toUpperCase() || "PORTFOLIO",
        realized_profit_inr: val,
        notes: "50/50 profit-to-savings sweep",
      });
      toast.success("50% locked into Protected Savings Vault!");
      setSweepProfit("");
      const svRes = (await getAquaProSavings().catch(() => null)) as SavingsPayload | null;
      if (svRes) setSavings(svRes);
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to record savings sweep"));
    } finally {
      setSweeping(false);
    }
  };

  // Derive top winners & losers straight from live positions so they never stay stale
  const { liveWinners, liveLosers } = useMemo(() => {
    const rows = [...(positionsView?.positions || [])].filter((p) => p.pnl_pct != null);
    const winners = [...rows].sort((a, b) => Number(b.pnl_pct || 0) - Number(a.pnl_pct || 0)).slice(0, 5);
    const losers = [...rows].sort((a, b) => Number(a.pnl_pct || 0) - Number(b.pnl_pct || 0)).slice(0, 5);
    return { liveWinners: winners, liveLosers: losers };
  }, [positionsView?.positions]);

  if (loading) {
    return (
      <div className="p-6">
        <div className="py-20 text-center">
          <Loader2 className="h-8 w-8 animate-spin mx-auto text-muted-foreground" />
          <p className="text-sm text-muted-foreground mt-3">Loading unified portfolio...</p>
        </div>
      </div>
    );
  }

  const posSummary = positionsView?.summary;
  const positionCount = posSummary?.total_positions ?? 0;
  const riskCount =
    (latestReview?.insights?.high_risk_holdings?.length || 0) +
    (latestReview?.insights?.early_warning_holdings?.length || 0) +
    (latestReview?.insights?.concentration_warnings?.length || 0);

  return (
    <div className="p-2.5 sm:p-3.5 space-y-2.5 max-w-[1720px] mx-auto">
      {/* Compact Terminal Header & Primary Actions */}
      <div className="rounded-md border border-border/80 bg-card/95 px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Wallet className="h-4 w-4 text-primary shrink-0" />
          <h1 className="text-sm font-bold uppercase tracking-wider font-mono">
            Portfolio &amp; Brokers
          </h1>
          <span className="text-[10px] font-mono text-muted-foreground">
            Sync: {formatSyncTime(positionsView?.last_sync)}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant="outline"
            className="h-7 px-2 text-[10px] font-mono uppercase tracking-wide"
            onClick={handleRefreshLivePrices}
            disabled={positionCount === 0 || busyBroker !== null}
          >
            <RefreshCw className={`h-3 w-3 mr-1 ${busyBroker === "live" ? "animate-spin" : ""}`} />
            Live Prices
          </Button>
          <Button
            size="sm"
            className="h-7 px-2.5 text-[10px] font-mono uppercase tracking-wide"
            onClick={runReview}
            disabled={runningReview || positionCount === 0}
          >
            {runningReview ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <ShieldCheck className="h-3 w-3 mr-1" />}
            Run Review
          </Button>
          {telegramStatus?.configured && latestReview && (
            <Button
              size="sm"
              variant="outline"
              className="h-7 px-2 text-[10px] font-mono uppercase tracking-wide"
              onClick={sendLatestReview}
              disabled={sendingTelegram}
            >
              {sendingTelegram ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <Send className="h-3 w-3 mr-1" />}
              TG
            </Button>
          )}
        </div>
      </div>

      {/* Compact Single-Row Broker Connection Strip */}
      <div className="rounded-md border border-border/80 bg-card/95 px-3 py-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
          <div className="flex flex-wrap items-center gap-3 sm:gap-5">
            {/* Dhan Status & Quick Actions */}
            <div className="flex flex-wrap items-center gap-2">
              {status?.token_active ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0" />
              ) : (
                <AlertTriangle className="h-4 w-4 text-amber-500 shrink-0" />
              )}
              <span className="font-semibold">DhanHQ v2:</span>
              <span className="text-muted-foreground">
                {status?.token_active
                  ? `Connected${status.can_auto_refresh ? " · TOTP Auto" : ""}`
                  : status?.can_auto_refresh
                    ? "Needs TOTP Refresh"
                    : "Inactive"}
              </span>
              {status?.token_active ? (
                <Button
                  size="sm"
                  variant="outline"
                  className="h-6 px-2 text-[11px]"
                  onClick={handleSyncDhan}
                  disabled={busyBroker !== null}
                >
                  {busyBroker === "dhan" ? "Syncing..." : "Sync Dhan"}
                </Button>
              ) : status?.can_auto_refresh ? (
                <Button
                  size="sm"
                  variant="outline"
                  className="h-6 px-2 text-[11px]"
                  onClick={refreshDhanViaTotp}
                  disabled={busyBroker !== null}
                >
                  Refresh TOTP
                </Button>
              ) : null}
              <Link href="/dhan" className="text-primary hover:underline inline-flex items-center gap-0.5">
                Hub <ExternalLink className="h-3 w-3" />
              </Link>
            </div>

            <div className="hidden sm:block h-4 w-px bg-border" />

            {/* Kite Status & 1-Click OAuth */}
            <div className="flex flex-wrap items-center gap-2">
              {kiteStatus?.token_active ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0" />
              ) : (
                <AlertTriangle className="h-4 w-4 text-orange-500 shrink-0" />
              )}
              <span className="font-semibold">Zerodha Kite:</span>
              <span className="text-muted-foreground">
                {kiteStatus?.token_active
                  ? "Connected"
                  : "Prices live · Login only for qty changes"}
              </span>
              {kiteStatus?.token_active && (
                <Button
                  size="sm"
                  variant="outline"
                  className="h-6 px-2 text-[11px]"
                  onClick={handleSyncKite}
                  disabled={busyBroker !== null}
                >
                  {busyBroker === "kite" ? "Syncing..." : "Sync Kite"}
                </Button>
              )}
              {kiteStatus?.configured && (
                <Button
                  size="sm"
                  variant={kiteStatus.token_active ? "ghost" : "default"}
                  className="h-6 px-2 text-[11px]"
                  onClick={connectKiteDirect}
                  disabled={busyBroker !== null}
                >
                  {kiteStatus.token_active ? "Reconnect" : "Connect Kite (1-Click)"}
                </Button>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-7 px-2.5 text-xs gap-1"
              onClick={() => setManualTab("autosell")}
            >
              <Clock className="h-3.5 w-3.5" />
              Auto-Sell (Dhan + Kite)
            </Button>
            <Link
              href="/settings#integrations"
              className={buttonVariants({ size: "sm", variant: "ghost", className: "h-7 px-2 text-xs" })}
              title="Broker & Telegram Settings"
            >
              <Settings className="h-3.5 w-3.5" />
            </Link>
          </div>
      </div>

      {/* Flush 5-Cell Hairline KPI Ribbon (Live Positions Data) */}
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 divide-y xl:divide-y-0 xl:divide-x divide-border/70 rounded-md border border-border/80 bg-card/95 overflow-hidden font-mono tabular-nums">
        <div className="px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Portfolio Value</div>
          <div className="text-lg font-bold leading-tight mt-0.5">{money(posSummary?.total_current)}</div>
          <div className="text-[10px] text-muted-foreground mt-0.5">
            {positionCount} pos ({posSummary?.dhan_count || 0}D · {posSummary?.kite_count || 0}K · {posSummary?.manual_count || 0}M)
          </div>
        </div>
        <div className="px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Invested</div>
          <div className="text-lg font-bold leading-tight mt-0.5">{money(posSummary?.total_invested)}</div>
          <div className="text-[10px] text-muted-foreground mt-0.5">Cost basis</div>
        </div>
        <div className="px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Unrealized P&amp;L</div>
          <div className={`text-lg font-bold leading-tight mt-0.5 ${pnlClass(posSummary?.total_pnl)}`}>
            {money(posSummary?.total_pnl)}
          </div>
          <div className={`text-[10px] mt-0.5 ${pnlClass(posSummary?.total_pnl_pct)}`}>
            {pct(posSummary?.total_pnl_pct)}
          </div>
        </div>
        <div className="px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Day P&amp;L</div>
          <div className={`text-lg font-bold leading-tight mt-0.5 ${pnlClass(posSummary?.total_day_pnl)}`}>
            {money(posSummary?.total_day_pnl)}
          </div>
          <div className={`text-[10px] mt-0.5 ${pnlClass(posSummary?.day_pnl_pct)}`}>
            {pct(posSummary?.day_pnl_pct)}
          </div>
        </div>
        <div className={`px-3 py-2 ${latestReview?.insights?.portfolio_status === "REVIEW_NEEDED" ? "bg-amber-500/8" : ""}`}>
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Health &amp; Review</div>
          <div className="text-sm font-bold truncate leading-tight mt-1">
            {latestReview?.insights?.portfolio_status || "NO REVIEW"}
          </div>
          <div className="text-[10px] text-muted-foreground mt-0.5">
            {latestReview ? `${latestReview.review_date} · ${riskCount} alerts` : "Run Review above"}
          </div>
        </div>
      </div>

      {/* Main Tabbed Workspace */}
      <Tabs value={activeTab} onValueChange={(v) => setManualTab(normalizePortfolioTab(v))}>
        <TabsList className="flex flex-wrap h-auto">
          <TabsTrigger value="holdings" className="text-[11px] font-mono uppercase tracking-wide">
            Holdings ({positionCount})
          </TabsTrigger>
          <TabsTrigger value="autosell" className="text-[11px] font-mono uppercase tracking-wide gap-1">
            <Clock className="h-3 w-3" /> Auto-Sell
          </TabsTrigger>
          <TabsTrigger value="brokers" className="text-[11px] font-mono uppercase tracking-wide">
            Auth / Sync
          </TabsTrigger>
          <TabsTrigger value="guard" className="text-[11px] font-mono uppercase tracking-wide">
            8-Layer Guard
          </TabsTrigger>
          <TabsTrigger value="risk" className="text-[11px] font-mono uppercase tracking-wide">
            Risk {riskCount > 0 ? `(${riskCount})` : ""}
          </TabsTrigger>
          <TabsTrigger value="history" className="text-[11px] font-mono uppercase tracking-wide">
            History ({history.length})
          </TabsTrigger>
        </TabsList>

        <TabsContent value="brokers" className="mt-2">
          <DhanBrokerHubPanel defaultTab="auth" />
        </TabsContent>

        <TabsContent value="holdings" className="space-y-2.5 mt-2">
          {latestReview?.insights?.plain_summary && (
            <div className="rounded-lg border bg-muted/30 px-3.5 py-2.5 text-xs sm:text-sm flex items-start gap-2">
              <ShieldCheck className="h-4 w-4 text-primary shrink-0 mt-0.5" />
              <span>{latestReview.insights.plain_summary}</span>
            </div>
          )}

          <PositionsPanel
            view={positionsView}
            reviewHoldings={latestReview?.holdings || []}
            dhanConnected={!!status?.token_active}
            kiteConnected={!!kiteStatus?.token_active}
            onReload={loadAll}
          />

          {liveWinners.length > 0 && (
            <div className="grid lg:grid-cols-2 gap-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm flex items-center gap-2">
                    <TrendingUp className="h-4 w-4 text-emerald-500" /> Top Gainers (Unrealized %)
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-1.5 text-xs sm:text-sm">
                  {liveWinners.map((h) => (
                    <div key={`win-${h.exchange}-${h.tradingsymbol}`} className="flex justify-between items-center">
                      <Link href={`/technicals?symbol=${encodeURIComponent(h.tradingsymbol)}`} className="font-medium hover:underline">
                        {h.tradingsymbol}
                      </Link>
                      <span className={`font-mono ${pnlClass(h.pnl_pct)}`}>
                        {money(h.pnl)} ({pct(h.pnl_pct)})
                      </span>
                    </div>
                  ))}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm flex items-center gap-2">
                    <TrendingDown className="h-4 w-4 text-rose-500" /> Bottom Laggards (Unrealized %)
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-1.5 text-xs sm:text-sm">
                  {liveLosers.map((h) => (
                    <div key={`lose-${h.exchange}-${h.tradingsymbol}`} className="flex justify-between items-center">
                      <Link href={`/technicals?symbol=${encodeURIComponent(h.tradingsymbol)}`} className="font-medium hover:underline">
                        {h.tradingsymbol}
                      </Link>
                      <span className={`font-mono ${pnlClass(h.pnl_pct)}`}>
                        {money(h.pnl)} ({pct(h.pnl_pct)})
                      </span>
                    </div>
                  ))}
                </CardContent>
              </Card>
            </div>
          )}
        </TabsContent>

        <TabsContent value="autosell" className="mt-3">
          <AutoSellPanel onGoToAuthTab={() => router.push("/dhan")} />
        </TabsContent>

        <TabsContent value="guard" className="mt-3">
          <PortfolioGuardVaultPanel
            portfolioEval={portfolioEval}
            savings={savings}
            sweepSymbol={sweepSymbol}
            setSweepSymbol={setSweepSymbol}
            sweepProfit={sweepProfit}
            setSweepProfit={setSweepProfit}
            sweeping={sweeping}
            onSweep={() => void handleSweep()}
          />
        </TabsContent>

        <TabsContent value="risk" className="mt-3">
          {latestReview ? (
            <RiskAndSectorsPanel review={latestReview} />
          ) : (
            <Card>
              <CardContent className="p-8 text-center text-sm text-muted-foreground">
                Click <strong>Run AI/Quant Review</strong> above to inspect risk flags, concentration warnings, and sector allocation.
              </CardContent>
            </Card>
          )}
        </TabsContent>

        <TabsContent value="history" className="mt-3">
          <Card>
            <CardContent className="p-0 overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Date</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead className="text-right">Value</TableHead>
                    <TableHead className="text-right">P&amp;L</TableHead>
                    <TableHead className="text-right">Review Flags</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {history.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={5} className="text-center py-6 text-muted-foreground">
                        No historical snapshots yet.
                      </TableCell>
                    </TableRow>
                  ) : (
                    history.map((r) => (
                      <TableRow key={r.review_id}>
                        <TableCell>{r.review_date}</TableCell>
                        <TableCell>{r.insights?.portfolio_status || "-"}</TableCell>
                        <TableCell className="text-right font-mono">{money(r.summary?.total_current)}</TableCell>
                        <TableCell className={`text-right font-mono ${pnlClass(r.summary?.total_pnl)}`}>
                          {pct(r.summary?.total_pnl_pct)}
                        </TableCell>
                        <TableCell className="text-right">
                          {(r.insights?.high_risk_holdings || []).length}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      <HelpSection title="How to Use Portfolio Hub" items={equityHelp} />
    </div>
  );
}

export default function EquityPortfolioAnalysisPage() {
  return (
    <Suspense
      fallback={
        <div className="p-6">
          <div className="py-20 text-center">
            <Loader2 className="h-8 w-8 animate-spin mx-auto text-muted-foreground" />
            <p className="text-sm text-muted-foreground mt-3">Loading unified portfolio...</p>
          </div>
        </div>
      }
    >
      <EquityPortfolioAnalysisContent />
    </Suspense>
  );
}
