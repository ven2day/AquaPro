"use client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  authDhanTotp,
  consumeDhanConsent,
  getCasStatus,
  getDhanCompanyInfo,
  getDhanMarketMovers,
  getDhanNews,
  getDhanStatus,
  getDhanTechnicals,
  renewDhanToken,
  saveDhanCredentials,
  startCasFeed,
  startDhanConsent,
  stopCasFeed,
  syncDhanPositions,
} from "@/lib/api";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { toast } from "sonner";
import { errorMessage, formatISTDateTime } from "@/lib/utils";
import { Zap, KeyRound, TrendingUp, Building2, Newspaper, Radio, AlertTriangle, RefreshCw } from "lucide-react";

interface DhanStatus {
  configured?: boolean;
  has_token?: boolean;
  token_active?: boolean;
  token_valid?: boolean;
  token_verified?: boolean;
  token_error?: string;
  token_validity?: string;
  can_auto_refresh?: boolean;
  masked_client_id?: string;
  auth_mode?: string;
}

interface CasSnapshot {
  symbol?: string;
  security_id?: string;
  exchange_segment?: string;
  ltp?: number;
  iep?: number;
  imbalance_quantity?: number;
  volume?: number;
  depth?: unknown[];
  [key: string]: unknown;
}

interface CasStatus {
  running?: boolean;
  connected?: boolean;
  subscribed_symbols?: string[];
  packets_received?: number;
  last_error?: string;
  snapshots?: Record<string, CasSnapshot>;
  [key: string]: unknown;
}

interface DhanActionResponse {
  dhan?: DhanStatus;
  login_url?: string;
  synced_count?: number;
}

export default function DhanHubPage() {
  const [status, setStatus] = useState<DhanStatus | null>(null);
  const [clientId, setClientId] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [pin, setPin] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [totpSecret, setTotpSecret] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiSecret, setApiSecret] = useState("");
  const [tokenId, setTokenId] = useState("");
  const [consentUrl, setConsentUrl] = useState("");

  // Data API states
  const [symbol, setSymbol] = useState("RELIANCE");
  const [timeframe, setTimeframe] = useState("D");
  const [companyInfo, setCompanyInfo] = useState<unknown>(null);
  const [dhanTech, setDhanTech] = useState<unknown>(null);
  const [stockError, setStockError] = useState<string | null>(null);

  const [moverSegment, setMoverSegment] = useState("NSE_EQ");
  const [moverInstrument, setMoverInstrument] = useState("EQUITY");
  const [moverCategory, setMoverCategory] = useState("PRICE_GAINERS");
  const [moverUniverse, setMoverUniverse] = useState("NIFTY_50");
  const [movers, setMovers] = useState<unknown>(null);
  const [moversError, setMoversError] = useState<string | null>(null);

  const [newsCategory, setNewsCategory] = useState("ALL");
  const [newsUniverse, setNewsUniverse] = useState("");
  const [newsList, setNewsList] = useState<unknown>(null);
  const [newsError, setNewsError] = useState<string | null>(null);

  const [casSymbols, setCasSymbols] = useState("RELIANCE, TCS, HDFCBANK");
  const [casState, setCasState] = useState<CasStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshingToken, setRefreshingToken] = useState(false);

  async function refreshStatus() {
    try {
      const [s, c] = (await Promise.all([getDhanStatus(), getCasStatus()])) as [DhanStatus, CasStatus];
      setStatus(s);
      setCasState(c);
    } catch {
      // ignore initial error
    }
  }

  useEffect(() => {
    void refreshStatus();
  }, []);

  useVisibleInterval(() => {
    void getCasStatus()
      .then((res) => setCasState(res as CasStatus))
      .catch(() => {});
  }, casState?.running ? 2000 : null);

  async function handleQuickTokenRefresh() {
    setRefreshingToken(true);
    try {
      const res = status?.can_auto_refresh
        ? ((await authDhanTotp({})) as DhanActionResponse)
        : ((await renewDhanToken()) as DhanActionResponse);
      setStatus(res.dhan ?? null);
      toast.success("DhanHQ v2 token refreshed");
      void refreshStatus();
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Unable to refresh Dhan token"));
      void refreshStatus();
    } finally {
      setRefreshingToken(false);
    }
  }

  async function handleSaveToken() {
    try {
      const res = (await saveDhanCredentials({
        client_id: clientId || undefined,
        access_token: accessToken || undefined,
        pin: pin || undefined,
        totp_secret: totpSecret || undefined,
        api_key: apiKey || undefined,
        api_secret: apiSecret || undefined,
      })) as DhanActionResponse;
      setStatus(res.dhan ?? null);
      setAccessToken("");
      toast.success("DhanHQ v2 credentials saved (server-side only)");
      void refreshStatus();
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Failed to save Dhan credentials"));
    }
  }

  async function handleTotpLogin() {
    setLoading(true);
    try {
      const res = (await authDhanTotp({
        client_id: clientId || undefined,
        pin: pin || undefined,
        totp_code: totpCode || undefined,
      })) as DhanActionResponse;
      setStatus(res.dhan ?? null);
      setTotpCode("");
      toast.success("DhanHQ v2 authenticated via PIN + TOTP");
    } catch (err: unknown) {
      toast.error(errorMessage(err, "TOTP auth failed"));
      void refreshStatus();
    } finally {
      setLoading(false);
    }
  }

  async function handleConsentStart() {
    try {
      const res = (await startDhanConsent({
        client_id: clientId || undefined,
        api_key: apiKey || undefined,
        api_secret: apiSecret || undefined,
      })) as DhanActionResponse;
      setConsentUrl(res.login_url || "");
      toast.success("Consent URL generated. Authorize in browser, then paste tokenId.");
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Consent start failed"));
    }
  }

  async function handleConsentConsume() {
    if (!tokenId.trim()) return;
    try {
      const res = (await consumeDhanConsent({ token_id: tokenId.trim() })) as DhanActionResponse;
      setStatus(res.dhan ?? null);
      setTokenId("");
      toast.success("DhanHQ v2 token activated via consent!");
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Consent consume failed"));
    }
  }

  async function handleRenew() {
    try {
      const res = (await renewDhanToken()) as DhanActionResponse;
      setStatus(res.dhan ?? null);
      toast.success("Access token renewed");
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Token renewal failed"));
      void refreshStatus();
    }
  }

  async function handleSyncHoldings() {
    try {
      const res = (await syncDhanPositions()) as DhanActionResponse;
      toast.success(`Synced ${res.synced_count ?? 0} Dhan holdings (read-only)`);
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Holdings sync failed"));
      void refreshStatus();
    }
  }

  async function handleFetchStockData() {
    setLoading(true);
    setStockError(null);
    try {
      const [ci, ti] = await Promise.all([
        getDhanCompanyInfo(symbol),
        getDhanTechnicals(symbol, timeframe),
      ]);
      setCompanyInfo(ci);
      setDhanTech(ti);
    } catch (err: unknown) {
      const msg = errorMessage(err, "Failed to fetch Dhan stock data");
      setStockError(msg);
      toast.error(msg);
      void refreshStatus();
    } finally {
      setLoading(false);
    }
  }

  async function handleFetchMovers() {
    setLoading(true);
    setMoversError(null);
    try {
      const res = await getDhanMarketMovers({
        exchange_segment: moverSegment,
        instrument: moverInstrument,
        category: moverCategory,
        universe: moverSegment.includes("EQ") ? moverUniverse : undefined,
        limit: 20,
      });
      setMovers(res);
    } catch (err: unknown) {
      const msg = errorMessage(err, "Market Movers request failed");
      setMoversError(msg);
      toast.error(msg);
      void refreshStatus();
    } finally {
      setLoading(false);
    }
  }

  async function handleFetchNews() {
    setLoading(true);
    setNewsError(null);
    try {
      const res = await getDhanNews({
        categories: [newsCategory],
        universe: newsUniverse || undefined,
        limit: 20,
      });
      setNewsList(res);
    } catch (err: unknown) {
      const msg = errorMessage(err, "Dhan News request failed");
      setNewsError(msg);
      toast.error(msg);
      void refreshStatus();
    } finally {
      setLoading(false);
    }
  }

  async function handleStartCas() {
    try {
      const syms = casSymbols.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
      const res = (await startCasFeed(syms)) as CasStatus;
      setCasState(res);
      toast.success("CAS Live Feed started");
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Failed to start CAS Live Feed"));
    }
  }

  async function handleStopCas() {
    try {
      const res = (await stopCasFeed()) as CasStatus;
      setCasState(res);
      toast.info("CAS Live Feed stopped");
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Failed to stop CAS Live Feed"));
    }
  }

  const tokenExpiredOrInvalid = Boolean(status?.has_token && !status?.token_active);
  const snapshotsMap = casState?.snapshots && typeof casState.snapshots === "object" ? casState.snapshots : {};
  const snapshotEntries = Object.entries(snapshotsMap);

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Zap className="h-6 w-6 text-primary" />
            DhanHQ v2 Data &amp; CAS Hub
          </h1>
          <p className="text-sm text-muted-foreground">
            Company Info, 24 Technical Indicators, Market Movers, Sentiment News Headlines, and CAS Live Feed.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {status?.token_active ? (
            <Badge variant="default">
              Connected ({status.masked_client_id})
            </Badge>
          ) : tokenExpiredOrInvalid ? (
            <Badge className="bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-amber-500/30">
              Token Expired / Invalid ({status?.masked_client_id})
            </Badge>
          ) : (
            <Badge variant="outline">Token Inactive</Badge>
          )}
          {tokenExpiredOrInvalid && (
            <Button variant="outline" size="sm" onClick={handleQuickTokenRefresh} disabled={refreshingToken}>
              <RefreshCw className={`h-3.5 w-3.5 mr-1 ${refreshingToken ? "animate-spin" : ""}`} />
              Refresh Dhan Token
            </Button>
          )}
          {status?.token_active && (
            <Button variant="outline" size="sm" onClick={handleSyncHoldings}>
              Sync Dhan Holdings
            </Button>
          )}
        </div>
      </div>

      {tokenExpiredOrInvalid && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-2 text-amber-800 dark:text-amber-300">
            <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
            <div>
              <p className="font-medium">DhanHQ v2 Token Expired or Invalid</p>
              <p className="text-xs opacity-90">
                {status?.token_error || "Dhan API rejected the stored 24h access token."} Historical market charts automatically fall back to yfinance until refreshed.
              </p>
            </div>
          </div>
          <Button size="sm" variant="outline" onClick={handleQuickTokenRefresh} disabled={refreshingToken}>
            <RefreshCw className={`h-3.5 w-3.5 mr-1 ${refreshingToken ? "animate-spin" : ""}`} />
            Refresh Dhan Token
          </Button>
        </div>
      )}

      <Tabs defaultValue="auth">
        <TabsList className="flex flex-wrap">
          <TabsTrigger value="auth"><KeyRound className="h-3.5 w-3.5 mr-1" />Auth &amp; Sync</TabsTrigger>
          <TabsTrigger value="stock"><Building2 className="h-3.5 w-3.5 mr-1" />Company &amp; 24 Tech</TabsTrigger>
          <TabsTrigger value="movers"><TrendingUp className="h-3.5 w-3.5 mr-1" />Market Movers</TabsTrigger>
          <TabsTrigger value="news"><Newspaper className="h-3.5 w-3.5 mr-1" />Sentiment News</TabsTrigger>
          <TabsTrigger value="cas"><Radio className="h-3.5 w-3.5 mr-1" />CAS Live Feed</TabsTrigger>
        </TabsList>

        <TabsContent value="auth" className="space-y-4 mt-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">DhanHQ v2 Credentials (Server-Side Only)</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <Input placeholder="Dhan Client ID" aria-label="Dhan Client ID" value={clientId} onChange={(e) => setClientId(e.target.value)} />
                <Input type="password" placeholder="24h Access Token (manual_token)" aria-label="24h Access Token" value={accessToken} onChange={(e) => setAccessToken(e.target.value)} />
                <Input type="password" placeholder="PIN (for totp_pin)" aria-label="Dhan PIN" value={pin} onChange={(e) => setPin(e.target.value)} />
                <Input type="password" placeholder="TOTP Secret Seed (optional)" aria-label="TOTP Secret Seed" value={totpSecret} onChange={(e) => setTotpSecret(e.target.value)} />
                <Input placeholder="API Key / App ID (for api_key_consent)" aria-label="API Key or App ID" value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
                <Input type="password" placeholder="API Secret" aria-label="API Secret" value={apiSecret} onChange={(e) => setApiSecret(e.target.value)} />
              </div>
              <div className="flex flex-wrap gap-2">
                <Button onClick={handleSaveToken}>Save Credentials</Button>
                <Button variant="secondary" onClick={handleRenew}>Renew Active Token</Button>
              </div>
              <div className="border-t pt-4 flex flex-wrap items-center gap-2">
                <Input className="w-44" placeholder="6-digit TOTP (optional)" aria-label="6-digit TOTP code" value={totpCode} onChange={(e) => setTotpCode(e.target.value)} />
                <Button variant="outline" onClick={handleTotpLogin} disabled={loading}>Login via PIN + TOTP</Button>
                <Button variant="outline" onClick={handleConsentStart}>Start Consent Login</Button>
              </div>
              {consentUrl && (
                <div className="p-3 rounded bg-muted space-y-2 text-xs">
                  <div>Open consent URL: <a className="underline text-cyan-500" href={consentUrl} target="_blank" rel="noreferrer">{consentUrl}</a></div>
                  <div className="flex gap-2">
                    <Input placeholder="Paste tokenId from redirect" aria-label="Consent tokenId" value={tokenId} onChange={(e) => setTokenId(e.target.value)} />
                    <Button size="sm" onClick={handleConsentConsume}>Consume Token</Button>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="stock" className="space-y-4 mt-4">
          <Card>
            <CardContent className="pt-6 flex flex-wrap gap-3 items-center">
              <Input className="w-48" aria-label="Stock symbol" value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} placeholder="RELIANCE" />
              <select aria-label="Indicator timeframe" className="h-9 rounded-md border bg-background px-3 text-sm" value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
                <option value="1">1m</option>
                <option value="5">5m</option>
                <option value="15">15m</option>
                <option value="D">Daily</option>
              </select>
              <Button onClick={handleFetchStockData} disabled={loading}>
                {loading ? "Loading..." : "Fetch Company Info & 24 Indicators"}
              </Button>
            </CardContent>
          </Card>
          {stockError && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{stockError}</span>
            </div>
          )}
          {(companyInfo !== null || dhanTech !== null) && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <Card>
                <CardHeader><CardTitle className="text-base">Company Info (CO, RATIOS, SHP)</CardTitle></CardHeader>
                <CardContent><pre className="text-xs overflow-auto max-h-96">{JSON.stringify(companyInfo, null, 2)}</pre></CardContent>
              </Card>
              <Card>
                <CardHeader><CardTitle className="text-base">24 Dhan Technical Indicators ({timeframe})</CardTitle></CardHeader>
                <CardContent><pre className="text-xs overflow-auto max-h-96">{JSON.stringify(dhanTech, null, 2)}</pre></CardContent>
              </Card>
            </div>
          )}
        </TabsContent>

        <TabsContent value="movers" className="space-y-4 mt-4">
          <Card>
            <CardContent className="pt-6 flex flex-wrap gap-3 items-center">
              <select aria-label="Exchange segment" className="h-9 rounded-md border bg-background px-3 text-sm" value={moverSegment} onChange={(e) => setMoverSegment(e.target.value)}>
                <option value="NSE_EQ">NSE_EQ</option>
                <option value="BSE_EQ">BSE_EQ</option>
                <option value="NSE_FNO">NSE_FNO</option>
                <option value="MCX_COMM">MCX_COMM</option>
              </select>
              <select aria-label="Instrument type" className="h-9 rounded-md border bg-background px-3 text-sm" value={moverInstrument} onChange={(e) => setMoverInstrument(e.target.value)}>
                <option value="EQUITY">EQUITY</option>
                <option value="OPTIDX">OPTIDX</option>
                <option value="OPTSTK">OPTSTK</option>
                <option value="FUTSTK">FUTSTK</option>
                <option value="FUTCOM">FUTCOM</option>
              </select>
              <select aria-label="Mover category" className="h-9 rounded-md border bg-background px-3 text-sm" value={moverCategory} onChange={(e) => setMoverCategory(e.target.value)}>
                <option value="PRICE_GAINERS">PRICE_GAINERS</option>
                <option value="PRICE_LOSERS">PRICE_LOSERS</option>
                <option value="TOP_VOLUME">TOP_VOLUME</option>
                <option value="HIGHEST_OI">HIGHEST_OI</option>
                <option value="OI_GAINERS">OI_GAINERS</option>
                <option value="OI_LOSERS">OI_LOSERS</option>
              </select>
              <select aria-label="Mover universe" className="h-9 rounded-md border bg-background px-3 text-sm" value={moverUniverse} onChange={(e) => setMoverUniverse(e.target.value)}>
                <option value="NIFTY_50">NIFTY_50</option>
                <option value="FNO_STOCKS">FNO_STOCKS</option>
                <option value="ALL">ALL</option>
              </select>
              <Button onClick={handleFetchMovers} disabled={loading}>Fetch Market Movers</Button>
            </CardContent>
          </Card>
          {moversError && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{moversError}</span>
            </div>
          )}
          {movers !== null && (
            <Card>
              <CardContent className="pt-6"><pre className="text-xs overflow-auto max-h-96">{JSON.stringify(movers, null, 2)}</pre></CardContent>
            </Card>
          )}
        </TabsContent>

        <TabsContent value="news" className="space-y-4 mt-4">
          <Card>
            <CardContent className="pt-6 flex flex-wrap gap-3 items-center">
              <select aria-label="News category" className="h-9 rounded-md border bg-background px-3 text-sm" value={newsCategory} onChange={(e) => setNewsCategory(e.target.value)}>
                {["ALL", "MARKETS", "COMPANIES", "ECONOMY", "IPO", "EARNINGS", "BANKING", "IT", "RBI", "FII_DII"].map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
              <select aria-label="News universe filter" className="h-9 rounded-md border bg-background px-3 text-sm" value={newsUniverse} onChange={(e) => setNewsUniverse(e.target.value)}>
                <option value="">All Stocks</option>
                <option value="PORTFOLIO">My Dhan Portfolio</option>
                <option value="WATCHLIST">My Dhan Watchlist</option>
              </select>
              <Button onClick={handleFetchNews} disabled={loading}>Fetch Dhan News</Button>
            </CardContent>
          </Card>
          {newsError && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{newsError}</span>
            </div>
          )}
          {newsList !== null && (
            <Card>
              <CardContent className="pt-6"><pre className="text-xs overflow-auto max-h-96">{JSON.stringify(newsList, null, 2)}</pre></CardContent>
            </Card>
          )}
        </TabsContent>

        <TabsContent value="cas" className="space-y-4 mt-4">
          <Card>
            <CardContent className="pt-6 flex flex-wrap gap-3 items-center">
              <Input className="flex-1 min-w-64" aria-label="CAS feed symbols" value={casSymbols} onChange={(e) => setCasSymbols(e.target.value)} placeholder="RELIANCE, TCS, NIFTY" />
              <Button onClick={handleStartCas}>Start CAS WebSocket</Button>
              <Button variant="destructive" onClick={handleStopCas}>Stop CAS Feed</Button>
              <Badge variant={casState?.connected ? "default" : "outline"}>
                {casState?.connected ? "Live Connected" : casState?.running ? "Connecting..." : "Stopped"}
              </Badge>
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle className="text-base">Live CAS Snapshots (IEP, Imbalance, 5-Level Depth)</CardTitle></CardHeader>
            <CardContent className="space-y-4">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="rounded-lg border bg-muted/40 p-3">
                  <p className="text-xs text-muted-foreground">Connection</p>
                  <p className="text-sm font-semibold mt-0.5">
                    {casState?.connected ? "Connected" : casState?.running ? "Connecting" : "Disconnected"}
                  </p>
                </div>
                <div className="rounded-lg border bg-muted/40 p-3">
                  <p className="text-xs text-muted-foreground">Feed Status</p>
                  <p className="text-sm font-semibold mt-0.5">{casState?.running ? "Running" : "Stopped"}</p>
                </div>
                <div className="rounded-lg border bg-muted/40 p-3">
                  <p className="text-xs text-muted-foreground">Subscribed Symbols</p>
                  <p className="text-sm font-semibold mt-0.5">{casState?.subscribed_symbols?.length ?? 0}</p>
                </div>
                <div className="rounded-lg border bg-muted/40 p-3">
                  <p className="text-xs text-muted-foreground">Packets Received</p>
                  <p className="text-sm font-semibold mt-0.5">{casState?.packets_received ?? 0}</p>
                </div>
              </div>

              {typeof casState?.last_error === "string" && casState.last_error && (
                <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-300">
                  Last feed notice: {casState.last_error}
                </div>
              )}

              {snapshotEntries.length > 0 ? (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  {snapshotEntries.map(([sym, snap]) => (
                    <div key={sym} className="rounded-lg border p-3 space-y-1.5">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-sm">{snap.symbol || sym}</span>
                        {snap.exchange_segment && <Badge variant="outline" className="text-[10px]">{snap.exchange_segment}</Badge>}
                      </div>
                      <div className="flex items-baseline justify-between text-xs">
                        <span className="text-muted-foreground">IEP / LTP</span>
                        <span className="font-mono font-semibold">
                          ₹{Number(snap.iep ?? snap.ltp ?? 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}
                        </span>
                      </div>
                      <div className="flex items-baseline justify-between text-xs">
                        <span className="text-muted-foreground">Imbalance Qty</span>
                        <span className="font-mono">{snap.imbalance_quantity ?? 0}</span>
                      </div>
                      {Array.isArray(snap.depth) && (
                        <div className="flex items-baseline justify-between text-xs">
                          <span className="text-muted-foreground">Depth Levels</span>
                          <span>{snap.depth.length}</span>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">
                  {casState?.running
                    ? `Subscribed to ${(casState.subscribed_symbols || []).join(", ") || "selected symbols"}. Waiting for live CAS packets...`
                    : "Start the CAS WebSocket feed above to stream live Call Auction Session snapshots."}
                </p>
              )}

              <details className="rounded-lg border bg-muted/20 p-2.5">
                <summary className="cursor-pointer text-xs font-medium text-muted-foreground select-none">
                  Raw JSON {casState?.updated_at ? `(${formatISTDateTime(String(casState.updated_at))})` : ""}
                </summary>
                <pre className="text-xs overflow-auto max-h-72 mt-2">{JSON.stringify(casState, null, 2)}</pre>
              </details>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
