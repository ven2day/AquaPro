"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { cviewUrl } from "@/lib/cview";
import { useSearchParams } from "next/navigation";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  authDhanTotp,
  consumeDhanConsent,
  getCasStatus,
  getDhanCompanyInfo,
  getDhanMarketMovers,
  getDhanNews,
  getDhanStatus,
  getDhanTechnicals,
  openPaperTrade,
  renewDhanToken,
  saveDhanCredentials,
  startCasFeed,
  startDhanConsent,
  stopCasFeed,
  syncDhanPositions,
} from "@/lib/api";
import { TickerSearch } from "@/components/TickerSearch";
import { AutoSellPanel } from "@/components/dhan/AutoSellPanel";
import { CanonicalSignalBadge } from "@/components/signals/UnifiedSignalView";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { toast } from "sonner";
import { errorMessage, formatISTDateTime } from "@/lib/utils";
import {
  AlertTriangle,
  Building2,
  CandlestickChart,
  CheckCircle2,
  Clock,
  ExternalLink,
  FlaskConical,
  KeyRound,
  Loader2,
  Newspaper,
  Radio,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  TrendingUp,
  Zap,
} from "lucide-react";

interface DhanStatus {
  configured?: boolean;
  has_token?: boolean;
  token_active?: boolean;
  token_valid?: boolean;
  token_verified?: boolean;
  token_error?: string;
  token_validity?: string;
  token_updated_at?: string;
  can_auto_refresh?: boolean;
  masked_client_id?: string;
  masked_access_token?: string;
  auth_mode?: string;
  has_api_key?: boolean;
  has_pin?: boolean;
  has_totp_secret?: boolean;
  api_base_url?: string;
  ws_url?: string;
  consecutive_auth_failures?: number;
}

interface CasDepthLevel {
  bid_price?: number;
  ask_price?: number;
  bid_quantity?: number;
  ask_quantity?: number;
  bid_orders?: number;
  ask_orders?: number;
}

interface CasSnapshot {
  symbol?: string;
  index_name?: string;
  security_id?: string;
  exchange_segment?: string;
  ltp?: number;
  iep?: number;
  indicative_value?: number;
  reference_price?: number;
  total_buy_quantity?: number;
  total_sell_quantity?: number;
  imbalance_quantity?: number;
  volume?: number;
  received_at?: string;
  depth?: CasDepthLevel[];
  [key: string]: unknown;
}

interface CasStatus {
  running?: boolean;
  connected?: boolean;
  subscriptions?: Array<{ ExchangeSegment?: string; SecurityId?: string }>;
  subscribed_symbols?: string[];
  snapshots_count?: number;
  packets_received?: number;
  reconnects?: number;
  last_error?: string;
  updated_at?: string;
  snapshots?: CasSnapshot[] | Record<string, CasSnapshot>;
  [key: string]: unknown;
}

interface DhanActionResponse {
  dhan?: DhanStatus;
  login_url?: string;
  synced_count?: number;
}

type JsonRecord = Record<string, unknown>;

function safeHttpsUrl(url?: string): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.toString() : null;
  } catch {
    return null;
  }
}

function isRecord(v: unknown): v is JsonRecord {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function toNum(v: unknown): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "") {
    const n = Number(v.replace(/,/g, ""));
    if (Number.isFinite(n)) return n;
  }
  return null;
}

function humanizeKey(raw: string): string {
  return raw
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .replace(/\b(pe|pb|roe|roce|eps|oi|ltp|iep|sma|ema|rsi|macd|adx|atr|shp)\b/gi, (m) => m.toUpperCase())
    .replace(/\b\w/g, (c) => c.toUpperCase())
    .trim();
}

function flattenScalarMetrics(obj: unknown, prefix = "", out: Map<string, string | number> = new Map()): Map<string, string | number> {
  if (!isRecord(obj)) return out;
  const skipKeys = new Set(["status", "remarks", "errorCode", "errorMessage", "dhanClientId"]);
  for (const [k, val] of Object.entries(obj)) {
    if (skipKeys.has(k) || val === null || val === undefined || val === "") continue;
    if (typeof val === "number" && Number.isFinite(val)) {
      const fullKey = `${prefix}${k}`;
      if (!out.has(fullKey)) out.set(fullKey, val);
    } else if (typeof val === "string") {
      const fullKey = `${prefix}${k}`;
      if (!out.has(fullKey)) out.set(fullKey, val);
    } else if (isRecord(val)) {
      const nextPrefix = k === "data" || k === "CO" || k === "RATIOS" || k === "SHP" ? prefix : `${prefix}${k}_`;
      flattenScalarMetrics(val, nextPrefix, out);
    }
  }
  return out;
}

interface TechnicalRow {
  indicator: string;
  detail: string;
  valueText: string;
  signal: "BUY" | "SELL" | "NEUTRAL";
}

function extractTechnicalRows(raw: unknown): TechnicalRow[] {
  if (!isRecord(raw)) return [];
  const root = isRecord(raw.data) ? raw.data : raw;
  const rows: TechnicalRow[] = [];
  const ignore = new Set(["securityId", "exchangeSegment", "instrument", "timeframe", "status"]);

  const evaluateSignal = (name: string, val: number): "BUY" | "SELL" | "NEUTRAL" => {
    const upper = name.toUpperCase();
    if (upper === "RSI_14" || upper.includes("RSI")) {
      if (val < 32 || (val >= 52 && val <= 69)) return "BUY";
      if (val > 73 || (val >= 35 && val <= 45)) return "SELL";
      return "NEUTRAL";
    }
    if (upper.includes("STOCH")) {
      if (val < 22 || (val > 50 && val <= 78)) return "BUY";
      if (val > 84 || (val >= 22 && val < 50)) return "SELL";
      return "NEUTRAL";
    }
    if (upper.includes("WILLR")) {
      if (val < -80 || (val > -50 && val <= -20)) return "BUY";
      if (val > -15 || (val >= -80 && val < -55)) return "SELL";
      return "NEUTRAL";
    }
    if (upper.includes("MACD_HIST") || upper === "ROC") {
      if (val > 0.25) return "BUY";
      if (val < -0.25) return "SELL";
    }
    return "NEUTRAL";
  };

  for (const [key, val] of Object.entries(root)) {
    if (ignore.has(key) || val === null || val === undefined) continue;
    const num = toNum(val);
    if (num !== null) {
      rows.push({
        indicator: key.toUpperCase(),
        detail: "Latest reading",
        valueText: num.toLocaleString("en-IN", { maximumFractionDigits: 2 }),
        signal: evaluateSignal(key, num),
      });
      continue;
    }
    if (Array.isArray(val)) {
      const parts: string[] = [];
      for (const item of val) {
        if (isRecord(item)) {
          const p = item.period ?? item.length ?? item.name ?? item.type ?? "";
          const v = toNum(item.value ?? item.val ?? item.price);
          if (v !== null) {
            parts.push(`${p ? `${p}: ` : ""}${v.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);
          }
        } else {
          const v = toNum(item);
          if (v !== null) parts.push(v.toLocaleString("en-IN", { maximumFractionDigits: 2 }));
        }
      }
      if (parts.length > 0) {
        rows.push({
          indicator: key.toUpperCase(),
          detail: `${parts.length} period(s)`,
          valueText: parts.slice(0, 6).join(" · "),
          signal: "NEUTRAL",
        });
      }
      continue;
    }
    if (isRecord(val)) {
      const single = toNum(val.value ?? val.val);
      if (single !== null && Object.keys(val).length <= 3) {
        rows.push({
          indicator: key.toUpperCase(),
          detail: String(val.signal ?? val.period ?? "Latest reading"),
          valueText: single.toLocaleString("en-IN", { maximumFractionDigits: 2 }),
          signal: evaluateSignal(key, single),
        });
      } else {
        const subParts: string[] = [];
        for (const [sk, sv] of Object.entries(val)) {
          const n = toNum(sv);
          if (n !== null) {
            subParts.push(`${sk}: ${n.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);
          } else if (isRecord(sv)) {
            for (const [ssk, ssv] of Object.entries(sv)) {
              const nn = toNum(ssv);
              if (nn !== null) {
                subParts.push(`${sk}.${ssk}: ${nn.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);
              }
            }
          }
        }
        if (subParts.length > 0) {
          rows.push({
            indicator: key.toUpperCase(),
            detail: `${subParts.length} level(s)`,
            valueText: subParts.slice(0, 6).join(" · "),
            signal: "NEUTRAL",
          });
        }
      }
    }
  }
  return rows;
}

interface MoverRow {
  symbol: string;
  name?: string;
  ltp: number | null;
  changePct: number | null;
  volume: number | null;
  oi: number | null;
}

function findFirstArray(raw: unknown): JsonRecord[] {
  if (Array.isArray(raw)) return raw.filter(isRecord);
  if (!isRecord(raw)) return [];
  for (const candidateKey of ["data", "movers", "items", "list", "results"]) {
    const sub = raw[candidateKey];
    if (Array.isArray(sub)) return sub.filter(isRecord);
    if (isRecord(sub)) {
      for (const v of Object.values(sub)) {
        if (Array.isArray(v) && v.some(isRecord)) return v.filter(isRecord);
      }
    }
  }
  for (const v of Object.values(raw)) {
    if (Array.isArray(v) && v.some(isRecord)) return v.filter(isRecord);
  }
  return [];
}

function extractMoversRows(raw: unknown): MoverRow[] {
  const arr = findFirstArray(raw);
  return arr
    .map((item) => {
      const symbol = String(
        item.tradingSymbol ??
          item.symbol ??
          item.underlyingSymbol ??
          item.displayName ??
          item.scripName ??
          item.securityId ??
          "",
      )
        .replace(/\.(NS|BO)$/i, "")
        .trim();
      const name = typeof item.displayName === "string" && item.displayName !== symbol ? item.displayName : undefined;
      const ltp = toNum(item.ltp ?? item.lastTradedPrice ?? item.lastPrice ?? item.close ?? item.price);
      const changePct = toNum(
        item.changePct ??
          item.perChange ??
          item.pChange ??
          item.percentChange ??
          item.priceChangePct ??
          item.netChangePct ??
          item.change_pct,
      );
      const volume = toNum(item.volume ?? item.totalTradedVolume ?? item.tradedVolume ?? item.vol);
      const oi = toNum(item.openInterest ?? item.oi ?? item.oiChange);
      return { symbol, name, ltp, changePct, volume, oi };
    })
    .filter((r) => Boolean(r.symbol));
}

interface DhanNewsItem {
  id: string;
  headline: string;
  summary?: string;
  sentiment: "POSITIVE" | "NEGATIVE" | "NEUTRAL";
  timestamp?: string;
  source?: string;
  stocks: string[];
  url?: string;
}

function extractNewsItems(raw: unknown): DhanNewsItem[] {
  let list: JsonRecord[] = [];
  if (isRecord(raw) && isRecord(raw.data) && Array.isArray(raw.data.latestNews)) {
    list = raw.data.latestNews.filter(isRecord);
  } else if (isRecord(raw) && Array.isArray(raw.latestNews)) {
    list = raw.latestNews.filter(isRecord);
  } else {
    list = findFirstArray(raw);
  }

  return list
    .map((item, idx) => {
      const headline = String(item.headline ?? item.title ?? item.newsTitle ?? "").trim();
      const summary =
        typeof (item.summary ?? item.description ?? item.content ?? item.body) === "string"
          ? String(item.summary ?? item.description ?? item.content ?? item.body).trim()
          : undefined;
      const rawSent = String(item.sentiment ?? item.sentimentTag ?? item.overallSentiment ?? "").toUpperCase();
      const sentiment: "POSITIVE" | "NEGATIVE" | "NEUTRAL" =
        rawSent.includes("POS") || rawSent.includes("BULL")
          ? "POSITIVE"
          : rawSent.includes("NEG") || rawSent.includes("BEAR")
            ? "NEGATIVE"
            : "NEUTRAL";
      const rawTs = item.publishTime ?? item.publishedAt ?? item.date ?? item.timestamp ?? item.createdAt;
      const timestamp =
        typeof rawTs === "string" || typeof rawTs === "number" ? String(rawTs) : undefined;
      const source =
        typeof (item.source ?? item.publisher ?? item.category) === "string"
          ? String(item.source ?? item.publisher ?? item.category)
          : undefined;
      const url = typeof (item.url ?? item.link ?? item.newsUrl) === "string" ? String(item.url ?? item.link ?? item.newsUrl) : undefined;

      const stocks: string[] = [];
      if (typeof item.stockName === "string" && item.stockName.trim()) stocks.push(item.stockName.trim());
      if (typeof item.symbol === "string" && item.symbol.trim()) stocks.push(item.symbol.trim());
      if (Array.isArray(item.stocks)) {
        for (const s of item.stocks) {
          if (typeof s === "string") stocks.push(s);
          else if (isRecord(s) && typeof (s.symbol ?? s.tradingSymbol ?? s.name) === "string") {
            stocks.push(String(s.symbol ?? s.tradingSymbol ?? s.name));
          }
        }
      }

      return {
        id: String(item.id ?? item.newsId ?? idx),
        headline,
        summary,
        sentiment,
        timestamp,
        source,
        stocks: Array.from(new Set(stocks)).slice(0, 4),
        url,
      };
    })
    .filter((n) => Boolean(n.headline));
}

export type DhanTab = "auth" | "autosell" | "movers" | "stock" | "news" | "cas";

function DhanHubContent({ defaultTab }: { defaultTab?: DhanTab }) {
  const searchParams = useSearchParams();
  const rawTab = searchParams.get("tab") as DhanTab | null;
  const resolvedTab: DhanTab =
    defaultTab ??
    (rawTab && ["auth", "autosell", "movers", "stock", "news", "cas"].includes(rawTab)
      ? rawTab
      : "auth");
  const [activeTab, setActiveTab] = useState<DhanTab>(resolvedTab);
  const [trackedTabKey, setTrackedTabKey] = useState<string>(defaultTab || rawTab || "");
  if (trackedTabKey !== (defaultTab || rawTab || "")) {
    setTrackedTabKey(defaultTab || rawTab || "");
    setActiveTab(resolvedTab);
  }
  const [status, setStatus] = useState<DhanStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [showCredEditor, setShowCredEditor] = useState(false);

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
  const [loadedMeta, setLoadedMeta] = useState<{ symbol: string; timeframe: string } | null>(null);
  const [stockError, setStockError] = useState<string | null>(null);
  const [stockLoading, setStockLoading] = useState(false);

  const [moverSegment, setMoverSegment] = useState("NSE_EQ");
  const [moverInstrument, setMoverInstrument] = useState("EQUITY");
  const [moverCategory, setMoverCategory] = useState("PRICE_GAINERS");
  const [moverUniverse, setMoverUniverse] = useState("NIFTY_50");
  const [movers, setMovers] = useState<unknown>(null);
  const [moversError, setMoversError] = useState<string | null>(null);
  const [moversLoading, setMoversLoading] = useState(false);

  const [newsCategory, setNewsCategory] = useState("ALL");
  const [newsUniverse, setNewsUniverse] = useState("");
  const [newsList, setNewsList] = useState<unknown>(null);
  const [newsError, setNewsError] = useState<string | null>(null);
  const [newsLoading, setNewsLoading] = useState(false);

  const [casSymbols, setCasSymbols] = useState("RELIANCE, TCS, HDFCBANK");
  const [casState, setCasState] = useState<CasStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [casBusy, setCasBusy] = useState(false);
  const [refreshingToken, setRefreshingToken] = useState(false);
  const [paperBusySymbol, setPaperBusySymbol] = useState<string | null>(null);

  const stockSeqRef = useRef(0);
  const moversSeqRef = useRef(0);
  const newsSeqRef = useRef(0);
  const autoFetchedRef = useRef<Set<DhanTab>>(new Set());

  const refreshStatus = useCallback(async () => {
    try {
      const [sRes, cRes] = await Promise.allSettled([getDhanStatus(), getCasStatus()]);
      if (sRes.status === "fulfilled") {
        const s = sRes.value as DhanStatus;
        setStatus(s);
        setStatusError(null);
        if (!s?.token_active) {
          setShowCredEditor(true);
        }
      } else {
        setStatusError(errorMessage(sRes.reason, "Failed to read Dhan status"));
      }
      if (cRes.status === "fulfilled") {
        setCasState(cRes.value as CasStatus);
      }
    } catch (err) {
      setStatusError(errorMessage(err, "Status refresh failed"));
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
  }, [refreshStatus]);

  useVisibleInterval(() => {
    void refreshStatus();
  }, 30_000);

  useEffect(() => {
    const onRefreshed = () => void refreshStatus();
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [refreshStatus]);

  useVisibleInterval(() => {
    void getCasStatus()
      .then((res) => setCasState(res as CasStatus))
      .catch(() => {});
  }, activeTab === "cas" && casState?.running ? 2000 : null);

  const handleFetchStockData = useCallback(async (symOverride?: string, tfOverride?: string) => {
    const targetSym = (symOverride ?? symbol).trim().toUpperCase();
    const targetTf = tfOverride ?? timeframe;
    if (!targetSym) return;
    const seq = ++stockSeqRef.current;
    setStockLoading(true);
    setStockError(null);
    try {
      const [ciRes, tiRes] = await Promise.allSettled([
        getDhanCompanyInfo(targetSym),
        getDhanTechnicals(targetSym, targetTf),
      ]);
      if (seq !== stockSeqRef.current) return;
      const errs: string[] = [];
      if (ciRes.status === "fulfilled") setCompanyInfo(ciRes.value);
      else {
        setCompanyInfo(null);
        errs.push(`Fundamentals: ${errorMessage(ciRes.reason, "failed")}`);
      }
      if (tiRes.status === "fulfilled") setDhanTech(tiRes.value);
      else {
        setDhanTech(null);
        errs.push(`Technicals: ${errorMessage(tiRes.reason, "failed")}`);
      }
      setLoadedMeta({ symbol: targetSym, timeframe: targetTf });
      if (errs.length > 0) {
        setStockError(errs.join(" · "));
        if (errs.length === 2) toast.error(errs.join(" · "));
      }
    } finally {
      if (seq === stockSeqRef.current) setStockLoading(false);
    }
  }, [symbol, timeframe]);

  const handleFetchMovers = useCallback(async () => {
    const seq = ++moversSeqRef.current;
    setMoversLoading(true);
    setMoversError(null);
    try {
      const res = await getDhanMarketMovers({
        exchange_segment: moverSegment,
        instrument: moverInstrument,
        category: moverCategory,
        universe: moverSegment.includes("EQ") ? moverUniverse : undefined,
        limit: 20,
      });
      if (seq !== moversSeqRef.current) return;
      setMovers(res);
    } catch (err: unknown) {
      if (seq !== moversSeqRef.current) return;
      const msg = errorMessage(err, "Market Movers request failed");
      setMoversError(msg);
      toast.error(msg);
      void refreshStatus();
    } finally {
      if (seq === moversSeqRef.current) setMoversLoading(false);
    }
  }, [moverSegment, moverInstrument, moverCategory, moverUniverse, refreshStatus]);

  const handleFetchNews = useCallback(async () => {
    const seq = ++newsSeqRef.current;
    setNewsLoading(true);
    setNewsError(null);
    try {
      const res = await getDhanNews({
        categories: [newsCategory],
        universe: newsUniverse || undefined,
        limit: 20,
      });
      if (seq !== newsSeqRef.current) return;
      setNewsList(res);
    } catch (err: unknown) {
      if (seq !== newsSeqRef.current) return;
      const msg = errorMessage(err, "Dhan News request failed");
      setNewsError(msg);
      toast.error(msg);
      void refreshStatus();
    } finally {
      if (seq === newsSeqRef.current) setNewsLoading(false);
    }
  }, [newsCategory, newsUniverse, refreshStatus]);

  // Lazy auto-fetch on deep-linked tab once Dhan status is active
  useEffect(() => {
    if (!status?.token_active) return;
    if (activeTab === "movers" && movers === null && !autoFetchedRef.current.has("movers")) {
      autoFetchedRef.current.add("movers");
      void handleFetchMovers();
    } else if (activeTab === "stock" && companyInfo === null && dhanTech === null && !autoFetchedRef.current.has("stock")) {
      autoFetchedRef.current.add("stock");
      void handleFetchStockData();
    } else if (activeTab === "news" && newsList === null && !autoFetchedRef.current.has("news")) {
      autoFetchedRef.current.add("news");
      void handleFetchNews();
    }
  }, [status?.token_active, activeTab, movers, companyInfo, dhanTech, newsList, handleFetchMovers, handleFetchStockData, handleFetchNews]);

  function handleTabChange(next: string) {
    const tab = (next as DhanTab) || "auth";
    setActiveTab(tab);
  }

  async function handleQuickTokenRefresh() {
    setRefreshingToken(true);
    try {
      const res = status?.can_auto_refresh
        ? ((await authDhanTotp({})) as DhanActionResponse)
        : ((await renewDhanToken()) as DhanActionResponse);
      if (res.dhan) setStatus(res.dhan);
      toast.success("DhanHQ v2 token refreshed & verified");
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
      if (res.dhan) setStatus(res.dhan);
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
      if (res.dhan) setStatus(res.dhan);
      setTotpCode("");
      toast.success("DhanHQ v2 authenticated via PIN + TOTP");
      void refreshStatus();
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
      if (res.dhan) setStatus(res.dhan);
      setTokenId("");
      toast.success("DhanHQ v2 token activated via consent!");
      void refreshStatus();
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Consent consume failed"));
    }
  }

  async function handleRenew() {
    try {
      const res = (await renewDhanToken()) as DhanActionResponse;
      if (res.dhan) setStatus(res.dhan);
      toast.success("Access token renewed");
      void refreshStatus();
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Token renewal failed"));
      void refreshStatus();
    }
  }

  async function handleSyncHoldings() {
    try {
      const res = (await syncDhanPositions()) as DhanActionResponse;
      toast.success(`Synced ${res.synced_count ?? 0} Dhan holdings into Equity Portfolio (read-only)`);
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Holdings sync failed"));
      void refreshStatus();
    }
  }

  async function handleStartCas() {
    setCasBusy(true);
    try {
      const syms = casSymbols.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
      const res = (await startCasFeed(syms)) as CasStatus;
      setCasState(res);
      toast.success("CAS Live Feed started");
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Failed to start CAS Live Feed"));
    } finally {
      setCasBusy(false);
    }
  }

  async function handleStartCasUniverse() {
    setCasBusy(true);
    try {
      const res = (await startCasFeed([], "nifty100_plus_csv")) as CasStatus;
      setCasState(res);
      toast.success(
        `CAS Live Feed subscribed to ${res.subscribed_symbols?.length ?? res.subscriptions?.length ?? 0} NIFTY 100 + My CSV symbols`,
      );
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Failed to subscribe NIFTY 100 + My CSV to CAS Feed"));
    } finally {
      setCasBusy(false);
    }
  }

  async function handleStopCas() {
    setCasBusy(true);
    try {
      const res = (await stopCasFeed()) as CasStatus;
      setCasState(res);
      toast.info("CAS Live Feed stopped");
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Failed to stop CAS Live Feed"));
    } finally {
      setCasBusy(false);
    }
  }

  const tokenExpiredOrInvalid = Boolean(status?.has_token && !status?.token_active);

  // Normalize CAS snapshots regardless of whether backend sends an Array or a Record
  const snapshotList = useMemo<CasSnapshot[]>(() => {
    const raw = casState?.snapshots;
    if (!raw) return [];
    if (Array.isArray(raw)) return raw;
    if (isRecord(raw)) {
      return Object.entries(raw).map(([key, val]) =>
        isRecord(val) ? ({ symbol: key, ...val } as CasSnapshot) : ({ symbol: key } as CasSnapshot),
      );
    }
    return [];
  }, [casState?.snapshots]);

  const subscribedCount =
    casState?.subscribed_symbols?.length ||
    casState?.subscriptions?.length ||
    (casState?.running ? snapshotList.length : 0);

  const packetsCount =
    (casState?.packets_received && casState.packets_received > 0
      ? casState.packets_received
      : casState?.snapshots_count) ?? snapshotList.length;

  const companyMetrics = useMemo(() => flattenScalarMetrics(companyInfo), [companyInfo]);
  const companyMetricsNorm = useMemo(() => {
    const m = new Map<string, { rawKey: string; value: string | number }>();
    for (const [k, v] of companyMetrics.entries()) {
      const norm = k.toLowerCase().replace(/[^a-z0-9]/g, "");
      if (!m.has(norm)) m.set(norm, { rawKey: k, value: v });
    }
    return m;
  }, [companyMetrics]);
  const technicalRows = useMemo(() => extractTechnicalRows(dhanTech), [dhanTech]);
  const moverRows = useMemo(() => extractMoversRows(movers), [movers]);
  const hasOi = useMemo(() => moverRows.some((r) => r.oi !== null), [moverRows]);
  const parsedNews = useMemo(() => extractNewsItems(newsList), [newsList]);

  const highlightMetricKeys = [
    ["MARKET_CAP", "Market Cap (Cr)"],
    ["PE_RATIO", "P/E Ratio"],
    ["PB_RATIO", "P/B Ratio"],
    ["EPS", "EPS (₹)"],
    ["DIVIDEND_YIELD", "Dividend Yield %"],
    ["PROMOTER_HOLDING", "Promoter Holding %"],
    ["FII_HOLDING", "FII Holding %"],
    ["DII_HOLDING", "DII Holding %"],
  ] as const;

  const matchedHighlightRawKeys = useMemo(() => {
    const s = new Set<string>();
    for (const [k] of highlightMetricKeys) {
      const hit = companyMetricsNorm.get(k.toLowerCase().replace(/[^a-z0-9]/g, ""));
      if (hit) s.add(hit.rawKey);
    }
    return s;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyMetricsNorm]);

  return (
    <div className="p-3 sm:p-5 space-y-4 max-w-[1440px] mx-auto">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
              <Zap className="h-5 w-5 text-primary" />
              DhanHQ v2 Broker &amp; Data Hub
            </h1>
            {status?.token_active ? (
              <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/35">
                <CheckCircle2 className="h-3 w-3 mr-1" />
                Connected ({status.masked_client_id})
              </Badge>
            ) : tokenExpiredOrInvalid ? (
              <Badge className="bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-amber-500/30">
                Token Expired / Invalid ({status?.masked_client_id})
              </Badge>
            ) : (
              <Badge variant="outline">Not Connected</Badge>
            )}
          </div>
          <p className="text-xs sm:text-sm text-muted-foreground mt-0.5">
            Powers fast NSE/BSE market candles across Live Signals &amp; Simulation, syncs your Dhan holdings (read-only), and exposes Dhan&apos;s live Movers, 24 Technicals, Sentiment News, and Closing Auction (CAS) stream.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {status?.has_token && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-8 text-xs gap-1.5"
              onClick={() => void handleQuickTokenRefresh()}
              disabled={refreshingToken}
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshingToken ? "animate-spin" : ""}`} />
              {status?.can_auto_refresh ? "Re-Auth via TOTP" : "Renew Token"}
            </Button>
          )}
          {status?.token_active && (
            <Button type="button" size="sm" className="h-8 text-xs" onClick={() => void handleSyncHoldings()}>
              Sync Dhan Holdings
            </Button>
          )}
        </div>
      </div>

      {statusError && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300 flex flex-wrap items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            {statusError}
          </span>
          <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => void refreshStatus()}>
            Retry Status
          </Button>
        </div>
      )}

      {tokenExpiredOrInvalid && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-sm flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-2 text-amber-800 dark:text-amber-300">
            <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
            <div>
              <p className="font-medium">DhanHQ v2 Token Expired or Invalid</p>
              <p className="text-xs opacity-90">
                {status?.token_error || "Dhan API rejected the stored 24h access token."} Charts and Live Signals automatically fall back to Yahoo Finance until refreshed.
              </p>
            </div>
          </div>
          <Button size="sm" variant="outline" onClick={() => void handleQuickTokenRefresh()} disabled={refreshingToken}>
            <RefreshCw className={`h-3.5 w-3.5 mr-1 ${refreshingToken ? "animate-spin" : ""}`} />
            Refresh Dhan Token
          </Button>
        </div>
      )}

      <Tabs value={activeTab} onValueChange={handleTabChange}>
        <TabsList className="flex flex-wrap h-auto p-1 bg-muted/60">
          <TabsTrigger value="auth" className="text-xs gap-1">
            <KeyRound className="h-3.5 w-3.5" /> Connection &amp; Sync
          </TabsTrigger>
          <TabsTrigger value="autosell" className="text-xs gap-1">
            <Clock className="h-3.5 w-3.5" /> Auto-Sell Rules
          </TabsTrigger>
          <TabsTrigger value="movers" className="text-xs gap-1">
            <TrendingUp className="h-3.5 w-3.5" /> Market Movers
          </TabsTrigger>
          <TabsTrigger value="stock" className="text-xs gap-1">
            <Building2 className="h-3.5 w-3.5" /> Company &amp; 24 Technicals
          </TabsTrigger>
          <TabsTrigger value="news" className="text-xs gap-1">
            <Newspaper className="h-3.5 w-3.5" /> Sentiment News
          </TabsTrigger>
          <TabsTrigger value="cas" className="text-xs gap-1">
            <Radio className="h-3.5 w-3.5" /> CAS Auction Feed
          </TabsTrigger>
        </TabsList>

        {/* === TAB 1: CONNECTION & HOLDINGS SYNC === */}
        <TabsContent value="auth" className="space-y-4 mt-3">
          <Card className={status?.token_active ? "border-emerald-500/35" : ""}>
            <CardHeader className="pb-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <CardTitle className="text-base flex items-center gap-2">
                  <ShieldCheck className={`h-5 w-5 ${status?.token_active ? "text-emerald-500" : "text-muted-foreground"}`} />
                  DhanHQ v2 Connection Health
                </CardTitle>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 text-xs gap-1"
                  onClick={() => setShowCredEditor((v) => !v)}
                >
                  <Settings2 className="h-3.5 w-3.5" />
                  {showCredEditor ? "Hide Credential Form" : "Update Credentials"}
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
                <div className="rounded-lg border border-border bg-muted/25 p-3">
                  <p className="text-muted-foreground">Status &amp; Client ID</p>
                  <p className="text-sm font-semibold mt-0.5">
                    {status?.token_active ? "Active & Verified" : "Inactive"}
                  </p>
                  <p className="text-[11px] text-muted-foreground font-mono mt-0.5">
                    {status?.masked_client_id || "No Client ID"}
                  </p>
                </div>

                <div className="rounded-lg border border-border bg-muted/25 p-3">
                  <p className="text-muted-foreground">Authentication Mode</p>
                  <p className="text-sm font-semibold mt-0.5">
                    {status?.auth_mode === "totp_pin"
                      ? "PIN + TOTP Auto-Auth"
                      : status?.auth_mode === "api_key_consent"
                        ? "API Key Consent"
                        : status?.auth_mode || "Auto"}
                  </p>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    {status?.can_auto_refresh
                      ? "Auto-rotates 24h session every 18h (no manual token needed)"
                      : "Manual token renewal"}
                  </p>
                </div>

                <div className="rounded-lg border border-border bg-muted/25 p-3">
                  <p className="text-muted-foreground">Stored Server Secrets</p>
                  <div className="flex flex-wrap gap-1 mt-1">
                    <Badge variant="outline" className="text-[10px]">
                      {status?.has_token ? "✓ Session JWT" : "✗ Session JWT"}
                    </Badge>
                    <Badge variant="outline" className="text-[10px]">
                      {status?.has_pin ? "✓ PIN" : "✗ PIN"}
                    </Badge>
                    <Badge variant="outline" className="text-[10px]">
                      {status?.has_totp_secret ? "✓ TOTP" : "✗ TOTP"}
                    </Badge>
                    <Badge variant="outline" className="text-[10px]">
                      {status?.has_api_key ? "✓ App Key & Secret" : "Optional Key"}
                    </Badge>
                  </div>
                </div>

                <div className="rounded-lg border border-border bg-muted/25 p-3">
                  <p className="text-muted-foreground">Token Validity / Updated</p>
                  <p className="text-sm font-semibold mt-0.5 truncate">
                    {status?.token_validity || (status?.token_active ? "Valid (24h JWT)" : "—")}
                  </p>
                  <p className="text-[11px] text-muted-foreground mt-0.5 truncate">
                    {status?.token_updated_at ? formatISTDateTime(status.token_updated_at) : "Read-only mode (no order execution)"}
                  </p>
                </div>
              </div>

              <div className="rounded-lg border border-border/70 bg-muted/15 p-3 text-xs text-muted-foreground flex flex-wrap items-center justify-between gap-2">
                <span>
                  <strong className="text-foreground">Where this is used automatically:</strong> Live Signals, Strategies, Charts, and Simulation use your DhanHQ v2 connection automatically for historical candles &amp; live NSE quotes (strictly read-only — AquaPro never places real broker orders).
                </span>
                <div className="flex items-center gap-2">
                  <Link href="/recommendations" className={buttonVariants({ variant: "outline", size: "sm", className: "h-7 text-xs" })}>
                    Open Live Signals
                  </Link>
                  <Link href="/equity-portfolio-analysis" className={buttonVariants({ variant: "outline", size: "sm", className: "h-7 text-xs" })}>
                    View Synced Portfolio
                  </Link>
                </div>
              </div>
            </CardContent>
          </Card>

          {showCredEditor && (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Update DhanHQ v2 Credentials (Server-Side Encrypted / Env)</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <p className="text-xs text-muted-foreground">
                  {status?.can_auto_refresh
                    ? "PIN + TOTP Auto-Auth is active — AquaPro automatically generates and rotates your 24h Dhan session in the background. You do NOT need to enter a 24h Access Token manually. Leave any field blank to keep its saved value."
                    : "Save Client ID + PIN + TOTP Secret so AquaPro auto-generates and rotates the 24h Dhan session automatically. Leave any field blank to keep its existing saved value."}
                </p>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <Input
                    autoComplete="off"
                    placeholder={status?.masked_client_id ? `Client ID (${status.masked_client_id})` : "Dhan Client ID"}
                    aria-label="Dhan Client ID"
                    value={clientId}
                    onChange={(e) => setClientId(e.target.value)}
                  />
                  <Input
                    type="password"
                    autoComplete="new-password"
                    placeholder={
                      status?.can_auto_refresh
                        ? "24h Access Token (auto-managed via PIN + TOTP)"
                        : status?.has_token
                          ? "24h Access Token (saved — enter to replace)"
                          : "24h Access Token (optional if using TOTP)"
                    }
                    aria-label="24h Access Token"
                    value={accessToken}
                    onChange={(e) => setAccessToken(e.target.value)}
                  />
                  <Input
                    type="password"
                    autoComplete="new-password"
                    placeholder={status?.has_pin ? "Dhan PIN (saved — enter to replace)" : "PIN (for totp_pin)"}
                    aria-label="Dhan PIN"
                    value={pin}
                    onChange={(e) => setPin(e.target.value)}
                  />
                  <Input
                    type="password"
                    autoComplete="new-password"
                    placeholder={status?.has_totp_secret ? "TOTP Secret Seed (saved — enter to replace)" : "TOTP Secret Seed (for auto-auth)"}
                    aria-label="TOTP Secret Seed"
                    value={totpSecret}
                    onChange={(e) => setTotpSecret(e.target.value)}
                  />
                  <Input
                    autoComplete="off"
                    placeholder={status?.has_api_key ? "API Key / App ID (saved — enter to replace)" : "API Key / App ID (optional)"}
                    aria-label="API Key or App ID"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                  />
                  <Input
                    type="password"
                    autoComplete="new-password"
                    placeholder={status?.has_api_key ? "API Secret (saved — enter to replace)" : "API Secret (optional)"}
                    aria-label="API Secret"
                    value={apiSecret}
                    onChange={(e) => setApiSecret(e.target.value)}
                  />
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => void handleSaveToken()}>Save Credentials</Button>
                  <Button variant="secondary" onClick={() => void handleRenew()}>
                    {status?.can_auto_refresh ? "Renew / Re-Auth Session" : "Renew Active Token"}
                  </Button>
                </div>
                <div className="border-t pt-4 flex flex-wrap items-center gap-2">
                  <Input
                    className="w-44"
                    autoComplete="one-time-code"
                    placeholder="6-digit TOTP (optional)"
                    aria-label="6-digit TOTP code"
                    value={totpCode}
                    onChange={(e) => setTotpCode(e.target.value)}
                  />
                  <Button variant="outline" onClick={() => void handleTotpLogin()} disabled={loading}>
                    Login via PIN + TOTP
                  </Button>
                  <Button variant="outline" onClick={() => void handleConsentStart()}>
                    Start Consent Login
                  </Button>
                </div>
                {consentUrl && (
                  <div className="p-3 rounded bg-muted space-y-2 text-xs">
                    <div className="break-all">
                      Open consent URL:{" "}
                      {safeHttpsUrl(consentUrl) ? (
                        <a className="underline text-cyan-600 dark:text-cyan-400 break-all" href={safeHttpsUrl(consentUrl)!} target="_blank" rel="noreferrer">
                          {consentUrl}
                        </a>
                      ) : (
                        <span className="font-mono break-all text-muted-foreground">{consentUrl}</span>
                      )}
                    </div>
                    <div className="flex gap-2">
                      <Input
                        placeholder="Paste tokenId from redirect"
                        aria-label="Consent tokenId"
                        value={tokenId}
                        onChange={(e) => setTokenId(e.target.value)}
                      />
                      <Button size="sm" onClick={() => void handleConsentConsume()}>
                        Consume Token
                      </Button>
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* === TAB 2: LIVE MARKET MOVERS === */}
        <TabsContent value="movers" className="space-y-4 mt-3">
          <Card className="py-0">
            <CardContent className="p-3.5 flex flex-wrap gap-2.5 items-center justify-between">
              <div className="flex flex-wrap gap-2 items-center">
                <select
                  aria-label="Exchange segment"
                  className="h-8 rounded-md border bg-background px-2.5 text-xs"
                  value={moverSegment}
                  onChange={(e) => setMoverSegment(e.target.value)}
                >
                  <option value="NSE_EQ">NSE Cash (NSE_EQ)</option>
                  <option value="BSE_EQ">BSE Cash (BSE_EQ)</option>
                  <option value="NSE_FNO">NSE Derivatives (NSE_FNO)</option>
                  <option value="MCX_COMM">MCX Commodities</option>
                </select>
                <select
                  aria-label="Instrument type"
                  className="h-8 rounded-md border bg-background px-2.5 text-xs"
                  value={moverInstrument}
                  onChange={(e) => setMoverInstrument(e.target.value)}
                >
                  <option value="EQUITY">Equity</option>
                  <option value="FUTSTK">Stock Futures</option>
                  <option value="OPTSTK">Stock Options</option>
                  <option value="OPTIDX">Index Options</option>
                </select>
                <select
                  aria-label="Mover category"
                  className="h-8 rounded-md border bg-background px-2.5 text-xs"
                  value={moverCategory}
                  onChange={(e) => setMoverCategory(e.target.value)}
                >
                  <option value="PRICE_GAINERS">Top Price Gainers</option>
                  <option value="PRICE_LOSERS">Top Price Losers</option>
                  <option value="TOP_VOLUME">Highest Volume</option>
                  <option value="HIGHEST_OI">Highest Open Interest</option>
                  <option value="OI_GAINERS">OI Gainers</option>
                  <option value="OI_LOSERS">OI Losers</option>
                </select>
                {moverSegment.includes("EQ") && (
                  <select
                    aria-label="Mover universe"
                    className="h-8 rounded-md border bg-background px-2.5 text-xs"
                    value={moverUniverse}
                    onChange={(e) => setMoverUniverse(e.target.value)}
                  >
                    <option value="NIFTY_50">NIFTY 50</option>
                    <option value="FNO_STOCKS">F&amp;O Stocks</option>
                    <option value="ALL">All Listed</option>
                  </select>
                )}
              </div>
              <Button size="sm" className="h-8 text-xs gap-1.5" onClick={() => void handleFetchMovers()} disabled={moversLoading}>
                {moversLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                Load Movers
              </Button>
            </CardContent>
          </Card>

          {moversError && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{moversError}</span>
            </div>
          )}

          {moverRows.length > 0 ? (
            <Card className="py-0 overflow-hidden">
              <div className="overflow-x-auto">
              <Table className="min-w-[620px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow className="bg-muted/35">
                    <TableHead className="w-10 text-xs">#</TableHead>
                    <TableHead className="text-xs">Stock</TableHead>
                    <TableHead className="text-xs text-right">LTP</TableHead>
                    <TableHead className="text-xs text-right">Change %</TableHead>
                    <TableHead className="text-xs text-right">Volume</TableHead>
                    {hasOi && (
                      <TableHead className="text-xs text-right">Open Interest</TableHead>
                    )}
                    <TableHead className="text-xs text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {moverRows.map((row, idx) => (
                    <TableRow key={`${row.symbol}-${idx}`}>
                      <TableCell className="text-xs text-muted-foreground">{idx + 1}</TableCell>
                      <TableCell>
                        <div className="font-semibold text-sm">{row.symbol}</div>
                        {row.name && <div className="text-[11px] text-muted-foreground">{row.name}</div>}
                      </TableCell>
                      <TableCell className="text-right font-mono text-sm tabular-nums">
                        {row.ltp !== null ? `₹${row.ltp.toLocaleString("en-IN", { maximumFractionDigits: 2 })}` : "—"}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs font-semibold tabular-nums">
                        {row.changePct !== null ? (
                          <span className={row.changePct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}>
                            {row.changePct >= 0 ? "+" : ""}
                            {row.changePct.toFixed(2)}%
                          </span>
                        ) : (
                          "—"
                        )}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums text-muted-foreground">
                        {row.volume !== null ? row.volume.toLocaleString("en-IN") : "—"}
                      </TableCell>
                      {hasOi && (
                        <TableCell className="text-right font-mono text-xs tabular-nums text-muted-foreground">
                          {row.oi !== null ? row.oi.toLocaleString("en-IN") : "—"}
                        </TableCell>
                      )}
                      <TableCell className="text-right">
                        <div className="inline-flex items-center gap-1 whitespace-nowrap">
                          <a
                            href={cviewUrl(row.symbol)}
                            className={buttonVariants({ variant: "outline", size: "sm", className: "h-7 px-2 text-xs gap-1" })}
                            title={`Open ${row.symbol} in Charts`}
                          >
                            <CandlestickChart className="h-3 w-3" /> Charts
                          </a>
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            className="h-7 px-2 text-xs gap-1"
                            disabled={paperBusySymbol === row.symbol}
                            onClick={() => {
                              setPaperBusySymbol(row.symbol);
                              void openPaperTrade({
                                ticker: row.symbol,
                                source: "scanner",
                                strategy: `Dhan ${moverCategory}`,
                                signal: (row.changePct ?? 0) >= 0 ? "BUY" : "SELL",
                              })
                                .then(() => toast.success(`Opened virtual paper trade on ${row.symbol}`))
                                .catch((e) => toast.error(errorMessage(e, "Failed to open paper trade")))
                                .finally(() => setPaperBusySymbol(null));
                            }}
                          >
                            <FlaskConical className="h-3 w-3" /> Paper
                          </Button>
                          <Link
                            href={`/analysis?ticker=${encodeURIComponent(row.symbol)}`}
                            className={buttonVariants({ variant: "ghost", size: "sm", className: "h-7 px-2 text-xs gap-1" })}
                          >
                            <Search className="h-3 w-3" /> AI
                          </Link>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              </div>
            </Card>
          ) : (
            <Card className="border-dashed">
              <CardContent className="py-10 text-center text-xs text-muted-foreground">
                {moversLoading
                  ? "Loading live Dhan market movers..."
                  : movers === null
                    ? "Click \"Load Movers\" above to fetch live NSE/BSE movers."
                    : "No market movers returned for this segment/category right now."}
              </CardContent>
            </Card>
          )}

        </TabsContent>

        {/* === TAB 3: COMPANY FUNDAMENTALS & 24 TECHNICAL INDICATORS === */}
        <TabsContent value="stock" className="space-y-4 mt-3">
          <Card className="py-0">
            <CardContent className="p-3.5 flex flex-wrap gap-2.5 items-center justify-between">
              <div className="flex flex-wrap gap-2 items-center">
                <div className="w-56">
                  <TickerSearch
                    value={symbol}
                    onChange={(val) => setSymbol(val.toUpperCase())}
                    placeholder="Search NSE symbol (RELIANCE, TCS)"
                    className="h-8 text-xs"
                  />
                </div>
                <select
                  aria-label="Indicator timeframe"
                  className="h-8 rounded-md border bg-background px-2.5 text-xs"
                  value={timeframe}
                  onChange={(e) => {
                    setTimeframe(e.target.value);
                    void handleFetchStockData(symbol, e.target.value);
                  }}
                >
                  <option value="D">Daily (1D)</option>
                  <option value="15">15 Minute</option>
                  <option value="5">5 Minute</option>
                  <option value="1">1 Minute</option>
                </select>
              </div>
              <Button
                size="sm"
                className="h-8 text-xs gap-1.5"
                onClick={() => void handleFetchStockData()}
                disabled={stockLoading}
              >
                {stockLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                Fetch Fundamentals &amp; 24 Indicators
              </Button>
            </CardContent>
          </Card>

          {stockError && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{stockError}</span>
            </div>
          )}

          {(companyMetrics.size > 0 || technicalRows.length > 0) ? (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
              {/* Company Fundamentals & Shareholding */}
              <Card className="lg:col-span-5">
                <CardHeader className="pb-2">
                  <CardTitle className="text-base">{loadedMeta?.symbol ?? symbol} — Fundamentals &amp; Shareholding</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="grid grid-cols-2 gap-2 text-xs">
                    {highlightMetricKeys.map(([k, label]) => {
                      const hit = companyMetricsNorm.get(k.toLowerCase().replace(/[^a-z0-9]/g, ""));
                      if (!hit) return null;
                      const val = hit.value;
                      return (
                        <div key={k} className="rounded-lg border border-border bg-muted/20 p-2.5">
                          <div className="text-[11px] text-muted-foreground">{label}</div>
                          <div className="text-sm font-semibold font-mono tabular-nums mt-0.5">
                            {typeof val === "number" ? val.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : val}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  <div className="rounded-lg border border-border overflow-hidden max-h-80 overflow-y-auto">
                    <Table>
                      <TableBody>
                        {Array.from(companyMetrics.entries())
                          .filter(([k]) => !matchedHighlightRawKeys.has(k))
                          .slice(0, 24)
                          .map(([k, v]) => (
                            <TableRow key={k}>
                              <TableCell className="text-xs text-muted-foreground py-1.5">{humanizeKey(k)}</TableCell>
                              <TableCell className="text-xs font-mono text-right py-1.5 tabular-nums">
                                {typeof v === "number" ? v.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : v}
                              </TableCell>
                            </TableRow>
                          ))}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>

              {/* 24 Technical Indicators */}
              <Card className="lg:col-span-7">
                <CardHeader className="pb-2">
                  <CardTitle className="text-base">
                    {loadedMeta?.symbol ?? symbol} — Dhan Server-Side Technicals ({(loadedMeta?.timeframe ?? timeframe) === "D" ? "Daily" : `${loadedMeta?.timeframe ?? timeframe}m`})
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="max-h-[460px] overflow-auto">
                    <Table className="min-w-[460px]">
                      <TableHeader className="sticky top-0 z-10 bg-card">
                        <TableRow className="bg-muted/35">
                          <TableHead className="text-xs">Indicator</TableHead>
                          <TableHead className="text-xs">Reading / Levels</TableHead>
                          <TableHead className="text-xs text-right">Bias</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {technicalRows.map((row) => (
                          <TableRow key={row.indicator}>
                            <TableCell>
                              <div className="font-semibold text-xs">{row.indicator}</div>
                              <div className="text-[10px] text-muted-foreground">{row.detail}</div>
                            </TableCell>
                            <TableCell className="font-mono text-xs tabular-nums">{row.valueText}</TableCell>
                            <TableCell className="text-right">
                              <CanonicalSignalBadge direction={row.signal} size="xs" />
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            </div>
          ) : (
            <Card className="border-dashed">
              <CardContent className="py-10 text-center text-xs text-muted-foreground">
                {stockLoading
                  ? `Fetching ${symbol} company fundamentals & 24 technical indicators...`
                  : companyInfo === null && dhanTech === null
                    ? "Select a symbol and click \"Fetch Fundamentals & 24 Indicators\"."
                    : `No fundamentals or technical indicator rows returned for ${loadedMeta?.symbol ?? symbol}.`}
              </CardContent>
            </Card>
          )}

        </TabsContent>

        {/* === TAB 4: SENTIMENT NEWS === */}
        <TabsContent value="news" className="space-y-4 mt-3">
          <Card className="py-0">
            <CardContent className="p-3.5 flex flex-wrap gap-2.5 items-center justify-between">
              <div className="flex flex-wrap gap-2 items-center">
                <select
                  aria-label="News category"
                  className="h-8 rounded-md border bg-background px-2.5 text-xs"
                  value={newsCategory}
                  onChange={(e) => setNewsCategory(e.target.value)}
                >
                  {["ALL", "MARKETS", "COMPANIES", "ECONOMY", "IPO", "EARNINGS", "BANKING", "IT", "RBI", "FII_DII"].map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="News universe filter"
                  className="h-8 rounded-md border bg-background px-2.5 text-xs"
                  value={newsUniverse}
                  onChange={(e) => setNewsUniverse(e.target.value)}
                >
                  <option value="">All Market News</option>
                  <option value="PORTFOLIO">My Dhan Portfolio</option>
                  <option value="WATCHLIST">My Dhan Watchlist</option>
                </select>
              </div>
              <Button size="sm" className="h-8 text-xs gap-1.5" onClick={() => void handleFetchNews()} disabled={newsLoading}>
                {newsLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                Refresh News
              </Button>
            </CardContent>
          </Card>

          {newsError && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{newsError}</span>
            </div>
          )}

          {parsedNews.length > 0 ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {parsedNews.map((item) => (
                <Card key={item.id} className="py-0">
                  <CardContent className="p-3.5 space-y-2">
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <Badge
                        variant="outline"
                        className={`text-[10px] ${
                          item.sentiment === "POSITIVE"
                            ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                            : item.sentiment === "NEGATIVE"
                              ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                              : "text-muted-foreground"
                        }`}
                      >
                        {item.sentiment}
                      </Badge>
                      <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                        {item.source && <span>{item.source}</span>}
                        {item.timestamp && <span>· {formatISTDateTime(item.timestamp)}</span>}
                      </div>
                    </div>
                    <h3 className="text-sm font-semibold leading-snug">{item.headline}</h3>
                    {item.summary && (
                      <p className="text-xs text-muted-foreground line-clamp-3 leading-relaxed">{item.summary}</p>
                    )}
                    <div className="flex items-center justify-between gap-2 pt-1">
                      <div className="flex flex-wrap gap-1">
                        {item.stocks.map((st) => (
                          <Badge key={st} variant="secondary" className="text-[10px]">
                            {st}
                          </Badge>
                        ))}
                      </div>
                      {safeHttpsUrl(item.url) && (
                        <a
                          href={safeHttpsUrl(item.url)!}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
                        >
                          Read <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          ) : (
            <Card className="border-dashed">
              <CardContent className="py-10 text-center text-xs text-muted-foreground">
                {newsLoading
                  ? "Loading Dhan sentiment headlines..."
                  : newsList === null
                    ? "Click \"Refresh News\" above to fetch latest headlines."
                    : "No Dhan sentiment news returned for this filter."}
              </CardContent>
            </Card>
          )}

        </TabsContent>

        {/* === TAB 5: CAS CLOSING AUCTION LIVE FEED === */}
        <TabsContent value="cas" className="space-y-4 mt-3">
          <Card className="py-0">
            <CardContent className="p-3.5 space-y-2.5">
              <div className="flex flex-wrap gap-2.5 items-center">
                <Input
                  className="flex-1 min-w-64 h-8 text-xs"
                  aria-label="CAS feed symbols"
                  value={casSymbols}
                  onChange={(e) => setCasSymbols(e.target.value)}
                  placeholder="RELIANCE, TCS, HDFCBANK"
                />
                <Button size="sm" className="h-8 text-xs" onClick={() => void handleStartCas()} disabled={casBusy}>
                  Start CAS WebSocket
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  className="h-8 text-xs"
                  disabled={casBusy}
                  onClick={() => void handleStartCasUniverse()}
                  title="Stream Closing Auction order-book imbalance for your NIFTY 100 + My CSV list directly into Live Signals & BTST predictions"
                >
                  Subscribe NIFTY 100 + My CSV
                </Button>
                <Button size="sm" variant="destructive" className="h-8 text-xs" onClick={() => void handleStopCas()} disabled={casBusy}>
                  Stop CAS Feed
                </Button>
                <Badge variant={casState?.connected ? "default" : "outline"}>
                  {casState?.connected ? "Live Connected" : casState?.running ? "Connecting..." : "Stopped"}
                </Badge>
              </div>
              <p className="text-[11px] text-muted-foreground">
                <strong>What CAS is:</strong> NSE&apos;s Closing Auction Session stream (3:15–3:30 PM IST) providing Indicative Equilibrium Price (IEP), buy/sell order imbalance, and 5-level auction depth. Outside the closing auction window, Dhan returns each stock&apos;s latest closing auction snapshot.
              </p>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-base">Live CAS Snapshots (IEP, Imbalance &amp; 5-Level Depth)</CardTitle>
            </CardHeader>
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
                  <p className="text-sm font-semibold tabular-nums mt-0.5">{subscribedCount}</p>
                </div>
                <div className="rounded-lg border bg-muted/40 p-3">
                  <p className="text-xs text-muted-foreground">Packets / Snapshots</p>
                  <p className="text-sm font-semibold tabular-nums mt-0.5">{packetsCount}</p>
                </div>
              </div>

              {typeof casState?.last_error === "string" && casState.last_error && (
                <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-300">
                  Last feed notice: {casState.last_error}
                </div>
              )}

              {snapshotList.length > 0 ? (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  {snapshotList.map((snap, idx) => {
                    const symLabel = snap.symbol || snap.index_name || snap.security_id || `SYM-${idx + 1}`;
                    const imb = Number(snap.imbalance_quantity ?? 0);
                    const buyQ = Number(snap.total_buy_quantity ?? 0);
                    const sellQ = Number(snap.total_sell_quantity ?? 0);
                    const bsRatioRaw = sellQ > 0 ? Number((buyQ / sellQ).toFixed(2)) : buyQ > 0 ? null : 0;
                    const bsLabel = bsRatioRaw === null ? "Buy Only" : `${bsRatioRaw}x`;
                    const bsRatio = bsRatioRaw ?? 5;
                    const iepNum = Number(snap.iep ?? snap.indicative_value ?? snap.ltp ?? 0);
                    const refNum = Number(snap.reference_price ?? 0);
                    const iepGapPct = iepNum > 0 && refNum > 0 ? ((iepNum - refNum) / refNum) * 100 : 0;
                    const isBullBtst = (bsRatio >= 1.35 && buyQ >= 500) || (imb > 0 && iepGapPct >= 0.3);
                    const isBearClose = (bsRatioRaw !== null && bsRatioRaw > 0 && bsRatioRaw <= 0.74 && sellQ >= 500) || (imb < 0 && iepGapPct <= -0.3);
                    const estNextOpen =
                      iepNum > 0
                        ? Number(
                            (
                              iepNum *
                              (1 +
                                (isBullBtst
                                  ? Math.min(0.008, Math.max(0.0025, (bsRatio - 1) * 0.004))
                                  : isBearClose
                                    ? -Math.min(0.008, Math.max(0.0025, (1 - Math.min(bsRatio, 0.95)) * 0.006))
                                    : 0))
                            ).toFixed(2),
                          )
                        : null;
                    return (
                      <div key={`${symLabel}-${idx}`} className="rounded-xl border border-border p-3.5 space-y-2">
                        <div className="flex items-center justify-between gap-1.5 flex-wrap">
                          <span className="font-semibold text-sm">{symLabel}</span>
                          <div className="flex items-center gap-1">
                            {isBullBtst ? (
                              <Badge
                                variant="outline"
                                className="text-[10px] border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                              >
                                BTST Bullish ({bsLabel})
                              </Badge>
                            ) : isBearClose ? (
                              <Badge
                                variant="outline"
                                className="text-[10px] border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                              >
                                Bearish Close ({bsLabel})
                              </Badge>
                            ) : buyQ > 0 || sellQ > 0 ? (
                              <Badge variant="outline" className="text-[10px]">
                                B/S {bsLabel}
                              </Badge>
                            ) : null}
                            {snap.exchange_segment && (
                              <Badge variant="outline" className="text-[10px]">
                                {snap.exchange_segment}
                              </Badge>
                            )}
                          </div>
                        </div>
                        <div className="grid grid-cols-2 gap-2 text-xs">
                          <div>
                            <span className="text-muted-foreground block text-[11px]">IEP / Est. Next Open</span>
                            <span className="font-mono font-semibold text-sm">
                              ₹{iepNum.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
                            </span>
                            {estNextOpen !== null && estNextOpen !== iepNum && (
                              <span className="block text-[10px] font-mono text-primary">
                                Est Open ₹{estNextOpen.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
                              </span>
                            )}
                          </div>
                          <div className="text-right">
                            <span className="text-muted-foreground block text-[11px]">Imbalance Qty</span>
                            <span
                              className={`font-mono font-semibold text-sm ${
                                imb > 0
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : imb < 0
                                    ? "text-rose-600 dark:text-rose-400"
                                    : ""
                              }`}
                            >
                              {imb > 0 ? "+" : ""}
                              {imb.toLocaleString("en-IN")}
                            </span>
                          </div>
                        </div>
                        {(snap.total_buy_quantity !== undefined || snap.reference_price !== undefined) && (
                          <div className="flex items-center justify-between text-[11px] text-muted-foreground pt-1 border-t border-border/60 font-mono">
                            <span>Ref ₹{Number(snap.reference_price ?? 0).toLocaleString("en-IN")}</span>
                            <span>
                              B:{Number(snap.total_buy_quantity ?? 0).toLocaleString("en-IN")} / S:
                              {Number(snap.total_sell_quantity ?? 0).toLocaleString("en-IN")}
                            </span>
                          </div>
                        )}
                        {Array.isArray(snap.depth) && snap.depth.length > 0 && (
                          <div className="pt-1 border-t border-border/60">
                            <div className="grid grid-cols-4 text-[10px] text-muted-foreground font-medium pb-0.5">
                              <span>Bid Qty</span>
                              <span className="text-right">Bid ₹</span>
                              <span className="text-right">Ask ₹</span>
                              <span className="text-right">Ask Qty</span>
                            </div>
                            {snap.depth.slice(0, 5).map((lvl, li) => (
                              <div key={li} className="grid grid-cols-4 text-[11px] font-mono tabular-nums">
                                <span className="text-emerald-600 dark:text-emerald-400">{lvl.bid_quantity ?? 0}</span>
                                <span className="text-right">{lvl.bid_price ?? 0}</span>
                                <span className="text-right">{lvl.ask_price ?? 0}</span>
                                <span className="text-right text-rose-600 dark:text-rose-400">{lvl.ask_quantity ?? 0}</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">
                  {casState?.running
                    ? "Subscribed to selected symbols. Waiting for CAS binary frames..."
                    : "Click \"Start CAS WebSocket\" above to stream Closing Auction Session snapshots."}
                </p>
              )}

            </CardContent>
          </Card>
        </TabsContent>

        {/* === TAB 6: AUTOMATED DAILY SELL ORDERS === */}
        <TabsContent value="autosell" className="space-y-4 mt-3">
          <AutoSellPanel onGoToAuthTab={() => handleTabChange("auth")} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

export function DhanBrokerHubPanel({ defaultTab }: { defaultTab?: DhanTab }) {
  return (
    <Suspense
      fallback={
        <div className="p-5 text-sm text-muted-foreground flex items-center gap-2">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading DhanHQ v2 Hub...
        </div>
      }
    >
      <DhanHubContent defaultTab={defaultTab} />
    </Suspense>
  );
}
