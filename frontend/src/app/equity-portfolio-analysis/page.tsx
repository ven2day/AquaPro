"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  authDhanTotp,
  createKiteSession,
  disconnectKiteSession,
  getDhanStatus,
  getEquityPortfolioReviewHistory,
  getKiteLoginUrl,
  getKiteStatus,
  getLatestEquityPortfolioReview,
  getPositions,
  getTelegramStatus,
  runEquityPortfolioReview,
  saveKiteCredentials,
  saveTelegramSettings,
  sendLatestEquityPortfolioReviewTelegram,
  sendTelegramTest,
} from "@/lib/api";
import { PositionsPanel } from "@/components/portfolio/PositionsPanel";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  KeyRound,
  Loader2,
  LogOut,
  PieChart,
  RefreshCw,
  ShieldCheck,
  Send,
  TrendingDown,
  TrendingUp,
  Wallet,
} from "lucide-react";
import { statusColors } from "@/lib/status-colors";
import { HelpSection } from "@/components/HelpSection";

const equityHelp = [
  {
    question: "How do I get holdings into the review?",
    answer: "Connect DhanHQ v2 or Zerodha Kite (read-only) and click Sync from DhanHQ v2 / Sync from Kite, or add a position manually. Sync is explicit and read-only; manual rows are always preserved.",
  },
  {
    question: "How does Zerodha Kite authentication work?",
    answer: "Set KITE_API_KEY, KITE_API_SECRET, and ZERODHA_CLIENT_ID in .env (or save them below), and set your Kite app Redirect URL to https://nse.ventoday.com/api/kite/callback. Zerodha requires one quick OAuth login per trading day.",
  },
  {
    question: "What does Run Review do?",
    answer: "It reviews the positions stored locally, calculates P&L, sector allocation, concentration warnings, and action flags, then saves a dated snapshot. It never places orders.",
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
    deliv_zscore?: number | null;
    early_drivers?: string[];
    early_warnings?: string[];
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
  return Number(value || 0) >= 0 ? "text-green-600 dark:text-green-300" : "text-red-600 dark:text-red-300";
}

function SummaryCards({ review }: { review: Review }) {
  const summary = review?.summary || {};
  const insights = review?.insights || {};
  return (
    <div className="grid grid-cols-2 xl:grid-cols-5 gap-3">
      <Card>
        <CardContent className="p-4">
          <p className="text-xs text-muted-foreground">Current Value</p>
          <p className="text-2xl font-bold">{money(summary.total_current)}</p>
          <p className="text-xs text-muted-foreground">{summary.total_holdings || 0} holdings</p>
        </CardContent>
      </Card>
      <Card>
        <CardContent className="p-4">
          <p className="text-xs text-muted-foreground">Invested</p>
          <p className="text-2xl font-bold">{money(summary.total_invested)}</p>
        </CardContent>
      </Card>
      <Card>
        <CardContent className="p-4">
          <p className="text-xs text-muted-foreground">Unrealized P&L</p>
          <p className={`text-2xl font-bold ${pnlClass(summary.total_pnl)}`}>{money(summary.total_pnl)}</p>
          <p className={`text-xs ${pnlClass(summary.total_pnl_pct)}`}>{pct(summary.total_pnl_pct)}</p>
        </CardContent>
      </Card>
      <Card>
        <CardContent className="p-4">
          <p className="text-xs text-muted-foreground">Day P&L</p>
          <p className={`text-2xl font-bold ${pnlClass(summary.total_day_pnl)}`}>{money(summary.total_day_pnl)}</p>
          <p className={`text-xs ${pnlClass(summary.day_pnl_pct)}`}>{pct(summary.day_pnl_pct)}</p>
        </CardContent>
      </Card>
      <Card className={insights.portfolio_status === "REVIEW_NEEDED" ? "border-yellow-200 dark:border-yellow-800" : ""}>
        <CardContent className="p-4">
          <p className="text-xs text-muted-foreground">Status</p>
          <p className="text-lg font-semibold">{insights.portfolio_status || "NO REVIEW"}</p>
          <p className="text-xs text-muted-foreground">{review?.review_date || "-"}</p>
        </CardContent>
      </Card>
    </div>
  );
}

function HoldingsTable({ holdings }: { holdings: Holding[] }) {
  return (
    <Card>
      <CardContent className="p-0">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Ticker</TableHead>
              <TableHead>Sector</TableHead>
              <TableHead className="text-right">Qty</TableHead>
              <TableHead className="text-right">Avg</TableHead>
              <TableHead className="text-right">LTP</TableHead>
              <TableHead className="text-right">Value</TableHead>
              <TableHead className="text-right">Alloc</TableHead>
              <TableHead className="text-right">P&L</TableHead>
              <TableHead>Action</TableHead>
              <TableHead>Reason</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {holdings.length === 0 ? (
              <TableRow>
                <TableCell colSpan={10} className="text-center py-8 text-muted-foreground">
                  No equity holdings found.
                </TableCell>
              </TableRow>
            ) : (
              holdings.map((h) => (
                <TableRow key={`${h.exchange}-${h.tradingsymbol}`}>
                  <TableCell className="font-medium">{h.tradingsymbol}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">{h.sector || "Other"}</TableCell>
                  <TableCell className="text-right">{h.quantity}</TableCell>
                  <TableCell className="text-right">{money(h.average_price)}</TableCell>
                  <TableCell className="text-right">{money(h.last_price)}</TableCell>
                  <TableCell className="text-right">{money(h.current_value)}</TableCell>
                  <TableCell className="text-right">{Number(h.allocation_pct || 0).toFixed(1)}%</TableCell>
                  <TableCell className={`text-right ${pnlClass(h.pnl)}`}>
                    {money(h.pnl)}
                    <div className="text-[10px]">{pct(h.pnl_pct)}</div>
                  </TableCell>
                  <TableCell>
                    <div className="space-y-1">
                      <Badge variant="outline" className={actionStyles[h.action || "WATCH"] || statusColors.neutral}>
                        {h.action || "WATCH"}
                      </Badge>
                      {h.swing_forecast?.prob_up_10d != null && (
                        <div
                          className={`text-[10px] font-mono font-semibold ${
                            h.swing_forecast.prob_up_10d >= 56
                              ? "text-emerald-600 dark:text-emerald-400"
                              : h.swing_forecast.prob_up_10d <= 44
                                ? "text-rose-600 dark:text-rose-400"
                                : "text-muted-foreground"
                          }`}
                        >
                          10D {h.swing_forecast.prob_up_10d >= 50 ? `UP ${h.swing_forecast.prob_up_10d}%` : `DN ${100 - h.swing_forecast.prob_up_10d}%`}
                          {h.swing_forecast.hmm_state ? ` · ${h.swing_forecast.hmm_state.slice(0, 5)}` : ""}
                        </div>
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="max-w-xs text-xs text-muted-foreground space-y-1">
                    <div>{(h.reasons || []).join(" ")}</div>
                    {h.early_warnings && h.early_warnings.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {h.early_warnings.slice(0, 2).map((ew) => (
                          <Badge
                            key={ew}
                            variant="outline"
                            className="text-[10px] border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                          >
                            {ew}
                          </Badge>
                        ))}
                      </div>
                    )}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}

function RiskPanel({ review }: { review: Review }) {
  const insights = review?.insights || {};
  const risks = insights.high_risk_holdings || [];
  const earlyWarn = insights.early_warning_holdings || [];
  const warnings = insights.concentration_warnings || [];
  return (
    <div className="grid lg:grid-cols-2 gap-4">
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base flex items-center gap-2">
            <AlertTriangle className="h-4 w-4" /> Review Flags &amp; Early Warnings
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
                    <p className="font-medium">{r.tradingsymbol}</p>
                    <Badge variant="outline" className={actionStyles[r.action] || statusColors.neutral}>{r.action}</Badge>
                  </div>
                  <p className="text-xs text-muted-foreground mt-1">{(r.reasons || []).join(" ")}</p>
                </div>
              ))}
              {earlyWarn.map((ew) => (
                <div
                  key={`ew-${ew.tradingsymbol}`}
                  className="rounded-lg border border-rose-500/35 bg-rose-500/5 p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <p className="font-medium">{ew.tradingsymbol}</p>
                    <span className="text-xs font-mono text-rose-700 dark:text-rose-300">
                      {ew.prob_up_10d != null ? `10D Up ${ew.prob_up_10d}%` : ""}
                      {ew.hmm_state ? ` · ${ew.hmm_state}` : ""}
                    </span>
                  </div>
                  <p className="text-xs text-rose-700 dark:text-rose-300 mt-1">
                    {ew.early_warnings.join(" · ")}
                  </p>
                </div>
              ))}
            </>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base flex items-center gap-2">
            <PieChart className="h-4 w-4" /> Concentration
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {warnings.length === 0 ? (
            <p className="text-sm text-muted-foreground">No concentration warnings.</p>
          ) : (
            warnings.map((w: string) => (
              <div key={w} className="rounded-lg border border-yellow-200 bg-yellow-50/40 p-3 text-sm dark:border-yellow-800 dark:bg-yellow-950/20">
                {w}
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function EquityPortfolioAnalysisContent() {
  const [status, setStatus] = useState<DhanStatus | null>(null);
  const [kiteStatus, setKiteStatus] = useState<KiteStatus | null>(null);
  const [latest, setLatest] = useState<LatestReviewResponse | null>(null);
  const [telegramStatus, setTelegramStatus] = useState<TelegramStatus | null>(null);
  const [history, setHistory] = useState<Review[]>([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [botToken, setBotToken] = useState("");
  const [chatId, setChatId] = useState("");
  const [savingTelegram, setSavingTelegram] = useState(false);
  const [sendingTelegram, setSendingTelegram] = useState(false);
  const [refreshingDhan, setRefreshingDhan] = useState(false);
  const [connectingKite, setConnectingKite] = useState(false);
  const [kiteRequestToken, setKiteRequestToken] = useState("");
  const [showKiteCreds, setShowKiteCreds] = useState(false);
  const [kiteApiKeyInput, setKiteApiKeyInput] = useState("");
  const [kiteApiSecretInput, setKiteApiSecretInput] = useState("");
  const [kiteClientIdInput, setKiteClientIdInput] = useState("");
  const [savingKiteCreds, setSavingKiteCreds] = useState(false);
  const [positionCount, setPositionCount] = useState(0);

  const latestReview = latest?.review || null;

  const load = async () => {
    setLoading(true);
    try {
      const [dhanStatus, kiteStatusRes, telegramStatusRes, latestReviewRes, historyRes, positionsRes] = await Promise.all([
        getDhanStatus() as Promise<DhanStatus>,
        getKiteStatus().catch(() => null) as Promise<KiteStatus | null>,
        getTelegramStatus().catch(() => null),
        getLatestEquityPortfolioReview().catch(() => ({ found: false, review: null })),
        getEquityPortfolioReviewHistory(30).catch(() => ({ reviews: [] })),
        getPositions().catch(() => ({ count: 0 })),
      ]);
      setStatus(dhanStatus);
      setKiteStatus(kiteStatusRes);
      setTelegramStatus(telegramStatusRes as TelegramStatus | null);
      setLatest(latestReviewRes as LatestReviewResponse);
      setHistory((historyRes as ReviewHistoryResponse).reviews || []);
      setPositionCount(Number((positionsRes as { count?: number }).count || 0));
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to load equity portfolio analysis"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const reqToken = params?.get("request_token") || "";
    const kiteFlag = params?.get("kite") || "";
    const kiteErr = params?.get("kite_error") || "";

    if (reqToken) {
      window.history.replaceState({}, "", window.location.pathname);
      setConnectingKite(true);
      createKiteSession({ request_token: reqToken })
        .then(() => {
          toast.success("Zerodha Kite connected (read-only). Click Sync from Kite to import holdings.");
        })
        .catch((e: unknown) => {
          toast.error(errorMessage(e, "Zerodha Kite OAuth exchange failed"));
        })
        .finally(() => {
          setConnectingKite(false);
          load();
        });
      return;
    }

    if (kiteFlag === "connected") {
      toast.success("Zerodha Kite connected (read-only). Click Sync from Kite to import holdings.");
      window.history.replaceState({}, "", window.location.pathname);
    } else if (kiteErr) {
      toast.error(`Kite login failed: ${kiteErr}`);
      window.history.replaceState({}, "", window.location.pathname);
    }

    load();
  }, []);

  const refreshDhanViaTotp = async () => {
    setRefreshingDhan(true);
    try {
      await authDhanTotp({});
      toast.success("DhanHQ v2 authenticated via PIN + TOTP");
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to refresh Dhan token via TOTP"));
    } finally {
      setRefreshingDhan(false);
    }
  };

  const startKiteOAuth = async () => {
    setConnectingKite(true);
    try {
      const res = (await getKiteLoginUrl()) as { login_url: string };
      window.location.href = res.login_url;
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to start Zerodha Kite login"));
      setConnectingKite(false);
    }
  };

  const exchangeManualKiteToken = async () => {
    if (!kiteRequestToken.trim()) {
      toast.error("Paste request_token or full redirect URL first");
      return;
    }
    setConnectingKite(true);
    try {
      await createKiteSession({ request_token: kiteRequestToken.trim() });
      setKiteRequestToken("");
      toast.success("Zerodha Kite session active (read-only)");
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to activate Zerodha Kite session"));
    } finally {
      setConnectingKite(false);
    }
  };

  const disconnectKite = async () => {
    setConnectingKite(true);
    try {
      await disconnectKiteSession();
      toast.success("Zerodha Kite session disconnected");
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to disconnect Kite session"));
    } finally {
      setConnectingKite(false);
    }
  };

  const saveKiteCredsForm = async () => {
    if (!kiteApiKeyInput.trim() && !kiteApiSecretInput.trim() && !kiteClientIdInput.trim()) {
      toast.error("Enter at least one Kite field to save");
      return;
    }
    setSavingKiteCreds(true);
    try {
      await saveKiteCredentials({
        ...(kiteApiKeyInput.trim() ? { api_key: kiteApiKeyInput.trim() } : {}),
        ...(kiteApiSecretInput.trim() ? { api_secret: kiteApiSecretInput.trim() } : {}),
        ...(kiteClientIdInput.trim() ? { user_id: kiteClientIdInput.trim().toUpperCase() } : {}),
      });
      setKiteApiKeyInput("");
      setKiteApiSecretInput("");
      setKiteClientIdInput("");
      setShowKiteCreds(false);
      toast.success("Zerodha Kite credentials saved");
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to save Kite credentials"));
    } finally {
      setSavingKiteCreds(false);
    }
  };

  const runReview = async () => {
    setRunning(true);
    try {
      const review = await runEquityPortfolioReview() as Review;
      setLatest({ found: true, review });
      await load();
      toast.success("Equity portfolio review saved");
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to run portfolio review"));
      load();
    } finally {
      setRunning(false);
    }
  };

  const saveTelegram = async () => {
    setSavingTelegram(true);
    try {
      const result = await saveTelegramSettings({ bot_token: botToken, chat_id: chatId, enabled: true }) as TelegramStatus;
      setTelegramStatus(result);
      setBotToken("");
      setChatId("");
      toast.success("Telegram settings saved");
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to save Telegram settings"));
    } finally {
      setSavingTelegram(false);
    }
  };

  const testTelegram = async () => {
    setSendingTelegram(true);
    try {
      await sendTelegramTest("Trading Agent Telegram notifications are connected.");
      toast.success("Telegram test sent");
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to send Telegram test"));
    } finally {
      setSendingTelegram(false);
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

  const visibleHoldings = useMemo(() => {
    return latestReview?.holdings || [];
  }, [latestReview]);
  const topWinners = latestReview?.summary?.top_winners || [];
  const topLosers = latestReview?.summary?.top_losers || [];

  if (loading) {
    return (
      <div className="p-6">
        <div className="py-20 text-center">
          <Loader2 className="h-8 w-8 animate-spin mx-auto text-muted-foreground" />
          <p className="text-sm text-muted-foreground mt-3">Loading portfolio state...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Wallet className="h-6 w-6" /> Equity Portfolio Analysis
          </h1>
          <p className="text-sm text-muted-foreground">Read-only DhanHQ v2, Zerodha Kite &amp; local holdings review with stored daily insights</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" onClick={runReview} disabled={running || positionCount === 0}>
            {running ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <ShieldCheck className="h-3 w-3 mr-1" />}
            Run Review
          </Button>
        </div>
      </div>

      <div className="grid lg:grid-cols-2 gap-4">
        {!status?.token_active ? (
          <Card className="border-amber-200 dark:border-amber-800">
            <CardContent className="p-5 flex flex-wrap items-center justify-between gap-4">
              <div>
                <p className="font-medium flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-amber-500" />
                  {status?.has_token ? "DhanHQ v2 session expired" : "DhanHQ v2 session not active"}
                  <Badge variant="outline" className={statusColors.info}>READ-ONLY</Badge>
                </p>
                <p className="text-sm text-muted-foreground mt-0.5">
                  {status?.can_auto_refresh
                    ? "PIN + TOTP auto-auth is configured — click Refresh via TOTP to re-authenticate immediately."
                    : status?.token_error || "Configure PIN + TOTP (or a token) in the Dhan Hub to sync live holdings."}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                {status?.can_auto_refresh && (
                  <Button size="sm" onClick={refreshDhanViaTotp} disabled={refreshingDhan}>
                    <RefreshCw className={`h-3.5 w-3.5 mr-1 ${refreshingDhan ? "animate-spin" : ""}`} />
                    Refresh via TOTP
                  </Button>
                )}
                <Link href="/dhan" className={buttonVariants({ variant: status?.can_auto_refresh ? "outline" : "default", size: "sm" })}>
                  <ExternalLink className="h-3 w-3 mr-1" /> Open Dhan Hub
                </Link>
              </div>
            </CardContent>
          </Card>
        ) : (
          <Card className="border-green-100 dark:border-green-800">
            <CardContent className="p-4 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-green-600 shrink-0" />
                <div>
                  <p className="text-sm font-medium flex items-center gap-2">
                    DhanHQ v2 connected
                    <Badge variant="outline" className={statusColors.info}>READ-ONLY</Badge>
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Client {status.masked_client_id || "configured"} ·{" "}
                    {status.can_auto_refresh
                      ? "PIN + TOTP Auto-Refresh Active (no manual daily token needed)"
                      : `mode ${status.auth_mode || "auto"}`}
                  </p>
                </div>
              </div>
            </CardContent>
          </Card>
        )}

        <Card className={kiteStatus?.token_active ? "border-green-100 dark:border-green-800" : "border-amber-200 dark:border-amber-800"}>
          <CardContent className="p-4 space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex items-start gap-2">
                {kiteStatus?.token_active ? (
                  <CheckCircle2 className="h-4 w-4 text-green-600 mt-0.5 shrink-0" />
                ) : (
                  <AlertTriangle className="h-4 w-4 text-amber-500 mt-0.5 shrink-0" />
                )}
                <div>
                  <p className="text-sm font-medium flex items-center gap-2">
                    {kiteStatus?.token_active
                      ? "Zerodha Kite connected"
                      : kiteStatus?.configured
                        ? "Zerodha Kite session not active"
                        : "Zerodha Kite not configured"}
                    <Badge variant="outline" className={statusColors.orange}>READ-ONLY</Badge>
                  </p>
                  <p className="text-xs text-muted-foreground mt-0.5">
                    {kiteStatus?.token_active
                      ? `Client ${kiteStatus.masked_client_id || "verified"}${kiteStatus.user_name ? ` · ${kiteStatus.user_name}` : ""} · Valid ${kiteStatus.token_date || "today"}`
                      : kiteStatus?.configured
                        ? kiteStatus.token_error ||
                          `API Key ${kiteStatus.masked_api_key || "saved"}${kiteStatus.masked_client_id ? ` · Client ${kiteStatus.masked_client_id}` : ""} · Complete daily Kite login to sync holdings.`
                        : "Set KITE_API_KEY, KITE_API_SECRET & ZERODHA_CLIENT_ID in .env or save credentials here."}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                {kiteStatus?.configured && (
                  <Button
                    size="sm"
                    variant={kiteStatus.token_active ? "outline" : "default"}
                    onClick={startKiteOAuth}
                    disabled={connectingKite}
                  >
                    {connectingKite ? <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" /> : <ExternalLink className="h-3.5 w-3.5 mr-1" />}
                    {kiteStatus.token_active ? "Reconnect" : "Connect Kite"}
                  </Button>
                )}
                {kiteStatus?.token_active && (
                  <Button size="sm" variant="ghost" onClick={disconnectKite} disabled={connectingKite} title="Disconnect Kite session">
                    <LogOut className="h-3.5 w-3.5" />
                  </Button>
                )}
                <Button size="sm" variant="outline" onClick={() => setShowKiteCreds((v) => !v)}>
                  <KeyRound className="h-3.5 w-3.5 mr-1" />
                  Credentials
                </Button>
              </div>
            </div>

            {kiteStatus?.configured && !kiteStatus?.token_active && (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <Input
                  aria-label="Kite request_token or redirect URL"
                  placeholder="Optional: paste request_token or redirect URL"
                  value={kiteRequestToken}
                  onChange={(e) => setKiteRequestToken(e.target.value)}
                  className="h-8 text-xs flex-1 min-w-48"
                />
                <Button size="sm" variant="outline" onClick={exchangeManualKiteToken} disabled={connectingKite || !kiteRequestToken.trim()}>
                  Activate
                </Button>
              </div>
            )}

            {showKiteCreds && (
              <div className="grid sm:grid-cols-3 gap-2 pt-2 border-t">
                <Input
                  placeholder={kiteStatus?.has_api_key ? `API Key (${kiteStatus.masked_api_key})` : "KITE_API_KEY"}
                  value={kiteApiKeyInput}
                  onChange={(e) => setKiteApiKeyInput(e.target.value)}
                  className="h-8 text-xs"
                />
                <Input
                  placeholder={kiteStatus?.has_api_secret ? "API Secret (saved)" : "KITE_API_SECRET"}
                  type="password"
                  value={kiteApiSecretInput}
                  onChange={(e) => setKiteApiSecretInput(e.target.value)}
                  className="h-8 text-xs"
                />
                <div className="flex gap-2">
                  <Input
                    placeholder={kiteStatus?.has_client_id ? `Client (${kiteStatus.masked_client_id})` : "ZERODHA_CLIENT_ID"}
                    value={kiteClientIdInput}
                    onChange={(e) => setKiteClientIdInput(e.target.value.toUpperCase())}
                    className="h-8 text-xs"
                  />
                  <Button size="sm" onClick={saveKiteCredsForm} disabled={savingKiteCreds}>
                    {savingKiteCreds ? <Loader2 className="h-3 w-3 animate-spin" /> : "Save"}
                  </Button>
                </div>
                <p className="sm:col-span-3 text-[11px] text-muted-foreground">
                  Kite Redirect URL: <code>https://nse.ventoday.com/api/kite/callback</code> (.env values override saved UI values).
                </p>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      <PositionsPanel
        dhanConnected={!!status?.token_active}
        kiteConnected={!!kiteStatus?.token_active}
        onPositionCountChange={setPositionCount}
      />

      <Card>
        <CardHeader>
          <CardTitle className="text-base flex items-center gap-2">
            <Send className="h-4 w-4" /> Telegram notifications
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-sm font-medium">
                {telegramStatus?.configured ? "Telegram is configured" : "Telegram is not configured"}
              </p>
              <p className="text-xs text-muted-foreground">
                {telegramStatus?.configured
                  ? `Bot ${telegramStatus.masked_bot_token || "saved"} · Chat ${telegramStatus.masked_chat_id || "saved"}`
                  : "Save your bot token and chat ID to send portfolio reviews."}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={testTelegram}
                disabled={!telegramStatus?.configured || sendingTelegram}
              >
                {sendingTelegram ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <Send className="h-3 w-3 mr-1" />}
                Test
              </Button>
              <Button
                size="sm"
                onClick={sendLatestReview}
                disabled={!telegramStatus?.configured || !latestReview || sendingTelegram}
              >
                {sendingTelegram ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <Send className="h-3 w-3 mr-1" />}
                Send Latest Review
              </Button>
            </div>
          </div>

          <div className="grid md:grid-cols-[1fr_1fr_auto] gap-3 items-end max-w-4xl">
            <div className="space-y-1">
              <label htmlFor="tg-bot-token" className="text-xs text-muted-foreground block">
                Telegram Bot Token
              </label>
              <Input
                id="tg-bot-token"
                aria-label="Telegram Bot Token"
                placeholder={telegramStatus?.configured ? "New bot token (optional update)" : "TELEGRAM_BOT_TOKEN"}
                type="password"
                value={botToken}
                onChange={(e) => setBotToken(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="tg-chat-id" className="text-xs text-muted-foreground block">
                Telegram Chat ID
              </label>
              <Input
                id="tg-chat-id"
                aria-label="Telegram Chat ID"
                placeholder={telegramStatus?.configured ? "New chat ID (optional update)" : "TELEGRAM_CHAT_ID"}
                value={chatId}
                onChange={(e) => setChatId(e.target.value)}
              />
            </div>
            <Button onClick={saveTelegram} disabled={savingTelegram || !botToken || !chatId}>
              {savingTelegram ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : null}
              {telegramStatus?.configured ? "Update" : "Save"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {latestReview ? (
        <>
          <SummaryCards review={latestReview} />
          <Card>
            <CardContent className="p-4">
              <p className="text-sm">{latestReview.insights?.plain_summary}</p>
            </CardContent>
          </Card>

          <Tabs defaultValue="holdings">
            <TabsList>
              <TabsTrigger value="holdings">Holdings ({visibleHoldings.length})</TabsTrigger>
              <TabsTrigger value="risk">Risk</TabsTrigger>
              <TabsTrigger value="sectors">Sectors</TabsTrigger>
              <TabsTrigger value="history">History ({history.length})</TabsTrigger>
            </TabsList>

            <TabsContent value="holdings">
              <HoldingsTable holdings={visibleHoldings} />
            </TabsContent>
            <TabsContent value="risk">
              <RiskPanel review={latestReview} />
            </TabsContent>
            <TabsContent value="sectors">
              <Card>
                <CardContent className="p-0">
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
                      {(latestReview.summary?.sector_allocation || []).map((s) => (
                        <TableRow key={s.sector}>
                          <TableCell className="font-medium">{s.sector}</TableCell>
                          <TableCell className="text-right">{money(s.value)}</TableCell>
                          <TableCell className="text-right">{Number(s.allocation_pct || 0).toFixed(1)}%</TableCell>
                          <TableCell className="text-sm text-muted-foreground">{(s.holdings || []).join(", ")}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </TabsContent>
            <TabsContent value="history">
              <Card>
                <CardContent className="p-0">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Date</TableHead>
                        <TableHead>Status</TableHead>
                        <TableHead className="text-right">Value</TableHead>
                        <TableHead className="text-right">P&L</TableHead>
                        <TableHead className="text-right">Review Flags</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {history.map((r) => (
                        <TableRow key={r.review_id}>
                          <TableCell>{r.review_date}</TableCell>
                          <TableCell>{r.insights?.portfolio_status || "-"}</TableCell>
                          <TableCell className="text-right">{money(r.summary?.total_current)}</TableCell>
                          <TableCell className={`text-right ${pnlClass(r.summary?.total_pnl)}`}>
                            {pct(r.summary?.total_pnl_pct)}
                          </TableCell>
                          <TableCell className="text-right">
                            {(r.insights?.high_risk_holdings || []).length}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </>
      ) : (
        <Card>
          <CardContent className="p-8 text-center">
            <PieChart className="h-8 w-8 mx-auto text-muted-foreground mb-3" />
            <p className="font-medium">No equity portfolio review saved yet</p>
            <p className="text-sm text-muted-foreground mt-1">
              Sync DhanHQ v2 / Zerodha Kite holdings or add positions above, then click Run Review in the header.
            </p>
          </CardContent>
        </Card>
      )}

      {topWinners.length > 0 && (
        <div className="grid lg:grid-cols-2 gap-4">
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base flex items-center gap-2">
                <TrendingUp className="h-4 w-4" /> Top Winners
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {topWinners.map((h) => (
                <div key={h.tradingsymbol} className="flex justify-between text-sm">
                  <span>{h.tradingsymbol}</span>
                  <span className={pnlClass(h.pnl_pct)}>{pct(h.pnl_pct)}</span>
                </div>
              ))}
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base flex items-center gap-2">
                <TrendingDown className="h-4 w-4" /> Top Losers
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {topLosers.map((h) => (
                <div key={h.tradingsymbol} className="flex justify-between text-sm">
                  <span>{h.tradingsymbol}</span>
                  <span className={pnlClass(h.pnl_pct)}>{pct(h.pnl_pct)}</span>
                </div>
              ))}
            </CardContent>
          </Card>
        </div>
      )}

      <HelpSection title="How to Use Equity Portfolio Analysis" items={equityHelp} />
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
            <p className="text-sm text-muted-foreground mt-3">Loading portfolio state...</p>
          </div>
        </div>
      }
    >
      <EquityPortfolioAnalysisContent />
    </Suspense>
  );
}
