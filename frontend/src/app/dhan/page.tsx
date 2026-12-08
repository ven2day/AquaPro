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
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import { Zap, KeyRound, TrendingUp, Building2, Newspaper, Radio } from "lucide-react";

interface DhanStatus {
  token_active?: boolean;
  masked_client_id?: string;
  auth_mode?: string;
}

interface CasStatus {
  running?: boolean;
  connected?: boolean;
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

  const [moverSegment, setMoverSegment] = useState("NSE_EQ");
  const [moverInstrument, setMoverInstrument] = useState("EQUITY");
  const [moverCategory, setMoverCategory] = useState("PRICE_GAINERS");
  const [moverUniverse, setMoverUniverse] = useState("NIFTY_50");
  const [movers, setMovers] = useState<unknown>(null);

  const [newsCategory, setNewsCategory] = useState("ALL");
  const [newsUniverse, setNewsUniverse] = useState("");
  const [newsList, setNewsList] = useState<unknown>(null);

  const [casSymbols, setCasSymbols] = useState("RELIANCE, TCS, HDFCBANK");
  const [casState, setCasState] = useState<CasStatus | null>(null);
  const [loading, setLoading] = useState(false);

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

  useEffect(() => {
    if (!casState?.running) return;
    const id = setInterval(() => {
      void getCasStatus()
        .then((res) => setCasState(res as CasStatus))
        .catch(() => {});
    }, 2000);
    return () => clearInterval(id);
  }, [casState?.running]);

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
    }
  }

  async function handleSyncHoldings() {
    try {
      const res = (await syncDhanPositions()) as DhanActionResponse;
      toast.success(`Synced ${res.synced_count ?? 0} Dhan holdings (read-only)`);
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Holdings sync failed"));
    }
  }

  async function handleFetchStockData() {
    setLoading(true);
    try {
      const [ci, ti] = await Promise.all([
        getDhanCompanyInfo(symbol),
        getDhanTechnicals(symbol, timeframe),
      ]);
      setCompanyInfo(ci);
      setDhanTech(ti);
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Failed to fetch Dhan stock data"));
    } finally {
      setLoading(false);
    }
  }

  async function handleFetchMovers() {
    setLoading(true);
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
      toast.error(errorMessage(err, "Market Movers request failed"));
    } finally {
      setLoading(false);
    }
  }

  async function handleFetchNews() {
    setLoading(true);
    try {
      const res = await getDhanNews({
        categories: [newsCategory],
        universe: newsUniverse || undefined,
        limit: 20,
      });
      setNewsList(res);
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Dhan News request failed"));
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

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Zap className="h-6 w-6 text-primary" />
            DhanHQ v2 Data & CAS Hub
          </h1>
          <p className="text-sm text-muted-foreground">
            Company Info, 24 Technical Indicators, Market Movers, Sentiment News Headlines, and CAS Live Feed.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant={status?.token_active ? "default" : "outline"}>
            {status?.token_active ? `Connected (${status.masked_client_id})` : "Token Inactive"}
          </Badge>
          {status?.token_active && (
            <Button variant="outline" size="sm" onClick={handleSyncHoldings}>
              Sync Dhan Holdings
            </Button>
          )}
        </div>
      </div>

      <Tabs defaultValue="auth">
        <TabsList className="flex flex-wrap">
          <TabsTrigger value="auth"><KeyRound className="h-3.5 w-3.5 mr-1" />Auth & Sync</TabsTrigger>
          <TabsTrigger value="stock"><Building2 className="h-3.5 w-3.5 mr-1" />Company & 24 Tech</TabsTrigger>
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
                <Input placeholder="Dhan Client ID" value={clientId} onChange={(e) => setClientId(e.target.value)} />
                <Input type="password" placeholder="24h Access Token (manual_token)" value={accessToken} onChange={(e) => setAccessToken(e.target.value)} />
                <Input type="password" placeholder="PIN (for totp_pin)" value={pin} onChange={(e) => setPin(e.target.value)} />
                <Input type="password" placeholder="TOTP Secret Seed (optional)" value={totpSecret} onChange={(e) => setTotpSecret(e.target.value)} />
                <Input placeholder="API Key / App ID (for api_key_consent)" value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
                <Input type="password" placeholder="API Secret" value={apiSecret} onChange={(e) => setApiSecret(e.target.value)} />
              </div>
              <div className="flex flex-wrap gap-2">
                <Button onClick={handleSaveToken}>Save Credentials</Button>
                <Button variant="secondary" onClick={handleRenew}>Renew Active Token</Button>
              </div>
              <div className="border-t pt-4 flex flex-wrap items-center gap-2">
                <Input className="w-44" placeholder="6-digit TOTP (optional)" value={totpCode} onChange={(e) => setTotpCode(e.target.value)} />
                <Button variant="outline" onClick={handleTotpLogin} disabled={loading}>Login via PIN + TOTP</Button>
                <Button variant="outline" onClick={handleConsentStart}>Start Consent Login</Button>
              </div>
              {consentUrl && (
                <div className="p-3 rounded bg-muted space-y-2 text-xs">
                  <div>Open consent URL: <a className="underline text-cyan-500" href={consentUrl} target="_blank" rel="noreferrer">{consentUrl}</a></div>
                  <div className="flex gap-2">
                    <Input placeholder="Paste tokenId from redirect" value={tokenId} onChange={(e) => setTokenId(e.target.value)} />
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
              <Input className="w-48" value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} placeholder="RELIANCE" />
              <select className="h-9 rounded-md border bg-background px-3 text-sm" value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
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
              <select className="h-9 rounded-md border bg-background px-3 text-sm" value={moverSegment} onChange={(e) => setMoverSegment(e.target.value)}>
                <option value="NSE_EQ">NSE_EQ</option>
                <option value="BSE_EQ">BSE_EQ</option>
                <option value="NSE_FNO">NSE_FNO</option>
                <option value="MCX_COMM">MCX_COMM</option>
              </select>
              <select className="h-9 rounded-md border bg-background px-3 text-sm" value={moverInstrument} onChange={(e) => setMoverInstrument(e.target.value)}>
                <option value="EQUITY">EQUITY</option>
                <option value="OPTIDX">OPTIDX</option>
                <option value="OPTSTK">OPTSTK</option>
                <option value="FUTSTK">FUTSTK</option>
                <option value="FUTCOM">FUTCOM</option>
              </select>
              <select className="h-9 rounded-md border bg-background px-3 text-sm" value={moverCategory} onChange={(e) => setMoverCategory(e.target.value)}>
                <option value="PRICE_GAINERS">PRICE_GAINERS</option>
                <option value="PRICE_LOSERS">PRICE_LOSERS</option>
                <option value="TOP_VOLUME">TOP_VOLUME</option>
                <option value="HIGHEST_OI">HIGHEST_OI</option>
                <option value="OI_GAINERS">OI_GAINERS</option>
                <option value="OI_LOSERS">OI_LOSERS</option>
              </select>
              <select className="h-9 rounded-md border bg-background px-3 text-sm" value={moverUniverse} onChange={(e) => setMoverUniverse(e.target.value)}>
                <option value="NIFTY_50">NIFTY_50</option>
                <option value="FNO_STOCKS">FNO_STOCKS</option>
                <option value="ALL">ALL</option>
              </select>
              <Button onClick={handleFetchMovers} disabled={loading}>Fetch Market Movers</Button>
            </CardContent>
          </Card>
          {movers !== null && (
            <Card>
              <CardContent className="pt-6"><pre className="text-xs overflow-auto max-h-96">{JSON.stringify(movers, null, 2)}</pre></CardContent>
            </Card>
          )}
        </TabsContent>

        <TabsContent value="news" className="space-y-4 mt-4">
          <Card>
            <CardContent className="pt-6 flex flex-wrap gap-3 items-center">
              <select className="h-9 rounded-md border bg-background px-3 text-sm" value={newsCategory} onChange={(e) => setNewsCategory(e.target.value)}>
                {["ALL", "MARKETS", "COMPANIES", "ECONOMY", "IPO", "EARNINGS", "BANKING", "IT", "RBI", "FII_DII"].map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
              <select className="h-9 rounded-md border bg-background px-3 text-sm" value={newsUniverse} onChange={(e) => setNewsUniverse(e.target.value)}>
                <option value="">All Stocks</option>
                <option value="PORTFOLIO">My Dhan Portfolio</option>
                <option value="WATCHLIST">My Dhan Watchlist</option>
              </select>
              <Button onClick={handleFetchNews} disabled={loading}>Fetch Dhan News</Button>
            </CardContent>
          </Card>
          {newsList !== null && (
            <Card>
              <CardContent className="pt-6"><pre className="text-xs overflow-auto max-h-96">{JSON.stringify(newsList, null, 2)}</pre></CardContent>
            </Card>
          )}
        </TabsContent>

        <TabsContent value="cas" className="space-y-4 mt-4">
          <Card>
            <CardContent className="pt-6 flex flex-wrap gap-3 items-center">
              <Input className="flex-1 min-w-64" value={casSymbols} onChange={(e) => setCasSymbols(e.target.value)} placeholder="RELIANCE, TCS, NIFTY" />
              <Button onClick={handleStartCas}>Start CAS WebSocket</Button>
              <Button variant="destructive" onClick={handleStopCas}>Stop CAS Feed</Button>
              <Badge variant={casState?.connected ? "default" : "outline"}>
                {casState?.connected ? "Live Connected" : casState?.running ? "Connecting..." : "Stopped"}
              </Badge>
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle className="text-base">Live CAS Snapshots (IEP, Imbalance, 5-Level Depth)</CardTitle></CardHeader>
            <CardContent>
              <pre className="text-xs overflow-auto max-h-96">{JSON.stringify(casState, null, 2)}</pre>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
