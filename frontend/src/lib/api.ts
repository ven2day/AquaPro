/**
 * Use an explicitly configured backend for cross-origin local development. In a
 * deployed build, an empty value keeps API and WebSocket traffic same-origin.
 */
function getApiBase(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL?.trim().replace(/\/$/, "");
  if (configured) return configured;

  // Keep the local two-process workflow usable on both loopback and LAN IPs
  // (e.g. 192.168.x.x:3000) without exposing deployment settings in the bundle.
  if (
    typeof window !== "undefined" &&
    (["localhost", "127.0.0.1", "::1", "[::1]"].includes(window.location.hostname) ||
      ["3000", "3001"].includes(window.location.port))
  ) {
    const hostname = window.location.hostname.includes(":")
      ? `[${window.location.hostname.replace(/^\[|\]$/g, "")}]`
      : window.location.hostname;
    return `${window.location.protocol}//${hostname}:8000`;
  }
  return "";
}

function getWebSocketBase(): string {
  const apiBase = getApiBase();
  const base = apiBase || (typeof window !== "undefined" ? window.location.origin : "http://localhost:3000");
  const url = new URL(base);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.origin;
}

function notifyAuthRequired() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("trading-agent:auth-required"));
  }
}

function notifyWebSocketUnavailable() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("trading-agent:websocket-unavailable"));
  }
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${encodeURIComponent(name)}=`;
  const value = document.cookie.split("; ").find((entry) => entry.startsWith(prefix));
  return value ? decodeURIComponent(value.slice(prefix.length)) : null;
}

let csrfToken: string | null = null;

function rememberCsrfToken(value: unknown) {
  if (typeof value === "string" && value) csrfToken = value;
}

async function getCsrfToken(apiBase: string): Promise<string | null> {
  const cookieToken = readCookie("trading_agent_csrf");
  if (cookieToken) {
    csrfToken = cookieToken;
    return cookieToken;
  }
  if (csrfToken) return csrfToken;

  // The CSRF cookie belongs to the API origin and is intentionally not
  // readable by a split-origin frontend. The authenticated status response
  // returns the same random token so the browser can still use the secure
  // double-submit check without weakening the cookie boundary.
  try {
    const response = await fetch(`${apiBase}/api/auth/status`, { credentials: "include" });
    if (response.ok) {
      const data = await response.json() as { csrf_token?: unknown };
      rememberCsrfToken(data.csrf_token);
    }
  } catch {
    // The actual write request will surface the connection/auth error.
  }
  return csrfToken;
}

type FetchAPIOptions = RequestInit & { timeoutMs?: number; cacheTtlMs?: number };

const MAX_GET_CACHE = 250;
const getCache = new Map<string, { expiresAt: number; data: unknown }>();
const inFlightGet = new Map<string, Promise<unknown>>();

function defaultGetCacheTtlMs(path: string): number {
  if (
    path.includes("force_refresh=true") ||
    path.includes("live=true") ||
    path.startsWith("/api/dhan/cas/status") ||
    path.startsWith("/api/cview/") ||
    path.startsWith("/api/footprint/") ||
    path.startsWith("/api/dhan/auto-sell") ||
    path.startsWith("/api/dhan/holdings") ||
    path.startsWith("/api/dhan/orders") ||
    path.startsWith("/api/dhan/status") ||
    path.startsWith("/api/kite/holdings") ||
    path.startsWith("/api/kite/orders") ||
    path.startsWith("/api/kite/status") ||
    path.startsWith("/api/positions") ||
    path.startsWith("/api/simulation/paper-trades") ||
    path.startsWith("/api/market-data/quote") ||
    path.startsWith("/api/market-data/market-status") ||
    path.startsWith("/api/performance/forward/status") ||
    path.startsWith("/api/settings/ollama/models") ||
    path.startsWith("/api/settings/ai-ops") ||
    path.startsWith("/api/regime/signal-performance")
  ) {
    return 0;
  }
  if (path.startsWith("/api/auth/status")) return 120_000;
  if (path.startsWith("/api/universes") || path.startsWith("/api/news/sources") || path.startsWith("/api/strategies/cyclical") || path.startsWith("/api/strategies/quant")) {
    return 120_000;
  }
  if (path.startsWith("/api/regime/") || path.startsWith("/api/predictor/scorecard")) {
    return 30_000;
  }
  if (
    path.startsWith("/api/strategies/support-resistance") ||
    path.startsWith("/api/recommend") ||
    path.startsWith("/api/orderblocks/terminal") ||
    path.startsWith("/api/predictor/top-setups") ||
    path.startsWith("/api/daily-verdict") ||
    path.startsWith("/api/decision/") ||
    path.startsWith("/api/market-data/freshness") ||
    path.startsWith("/api/watchlist")
  ) {
    return 5_000;
  }
  return 10_000;
}

export function invalidateApiCache(prefix = "") {
  if (!prefix) {
    getCache.clear();
    return;
  }
  for (const key of Array.from(getCache.keys())) {
    if (key.includes(prefix)) getCache.delete(key);
  }
}

function setGetCache(key: string, data: unknown, ttlMs: number) {
  if (ttlMs <= 0) return;
  if (getCache.size >= MAX_GET_CACHE) {
    const oldest = getCache.keys().next().value;
    if (oldest !== undefined) getCache.delete(oldest);
  }
  getCache.set(key, { expiresAt: Date.now() + ttlMs, data });
}

export async function fetchAPI<T>(path: string, options?: FetchAPIOptions): Promise<T> {
  const apiBase = getApiBase();
  const { timeoutMs, cacheTtlMs, ...requestInit } = options || {};
  const method = (requestInit.method || "GET").toUpperCase();
  const cacheKey = `${apiBase}${path}`;
  const effectiveTtl = method === "GET" ? (cacheTtlMs !== undefined ? cacheTtlMs : defaultGetCacheTtlMs(path)) : 0;

  if (method === "GET" && effectiveTtl > 0) {
    const hit = getCache.get(cacheKey);
    if (hit && hit.expiresAt > Date.now()) {
      return hit.data as T;
    }
    const existingFlight = inFlightGet.get(cacheKey);
    if (existingFlight) {
      return existingFlight as Promise<T>;
    }
  }

  const runRequest = async (): Promise<T> => {
    let res: Response;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let internalController: AbortController | null = null;
    let signal = requestInit.signal;

    if (timeoutMs && timeoutMs > 0) {
      internalController = new AbortController();
      const externalSignal = requestInit.signal;
      if (externalSignal) {
        if (externalSignal.aborted) {
          internalController.abort();
        } else {
          externalSignal.addEventListener("abort", () => internalController?.abort(), { once: true });
        }
      }
      signal = internalController.signal;
      timer = setTimeout(() => internalController?.abort(), timeoutMs);
    }

    try {
      const headers = new Headers(requestInit.headers);
      if (requestInit.body !== undefined && requestInit.body !== null) {
        headers.set("Content-Type", "application/json");
      }
      if (["POST", "PUT", "PATCH", "DELETE"].includes(method) && path !== "/api/auth/login") {
        const token = await getCsrfToken(apiBase);
        if (token) headers.set("X-CSRF-Token", token);
      }
      res = await fetch(`${apiBase}${path}`, {
        ...requestInit,
        signal,
        credentials: "include",
        headers,
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        if (requestInit.signal?.aborted) {
          throw err;
        }
        throw new Error("Request timed out or was cancelled. Try a smaller universe or refresh cached data.");
      }
      throw new Error(`Cannot connect to backend at ${apiBase}. Is it running?`);
    } finally {
      if (timer) clearTimeout(timer);
    }
    if (res.status === 401) {
      invalidateApiCache("/api/auth/status");
      notifyAuthRequired();
      throw new Error("Authentication required. Please sign in to continue.");
    }
    if (!res.ok) {
      let detail = "";
      try {
        const body = await res.json() as { detail?: unknown };
        if (typeof body?.detail === "string") detail = body.detail;
      } catch {
        // Non-JSON error body; fall back to the status line.
      }
      throw new Error(detail || `API error: ${res.status} ${res.statusText}`);
    }
    const data = await res.json() as T & { csrf_token?: unknown };
    rememberCsrfToken(data?.csrf_token);
    if (method === "GET" && effectiveTtl > 0) {
      setGetCache(cacheKey, data, effectiveTtl);
    } else if (
      method !== "GET" &&
      !path.startsWith("/api/aquapro/protection/evaluate") &&
      !path.startsWith("/api/auto-scanner/threshold-scan") &&
      !path.startsWith("/api/scanner/run")
    ) {
      invalidateApiCache();
    }
    return data;
  };

  if (method === "GET" && effectiveTtl > 0) {
    const p = runRequest().finally(() => {
      inFlightGet.delete(cacheKey);
    });
    inFlightGet.set(cacheKey, p);
    return p;
  }
  return runRequest();
}

// Market Data
export const searchStocks = (query: string) => fetchAPI(`/api/market-data/search?q=${encodeURIComponent(query)}`);
export const getQuote = (ticker: string) => fetchAPI(`/api/market-data/quote/${ticker}`);
export const getChartData = (ticker: string, period = "3mo", interval = "1d", forceRefresh = false) =>
  fetchAPI(`/api/market-data/chart/${ticker}?period=${period}&interval=${interval}&force_refresh=${forceRefresh}`);
export const getFundamentals = (ticker: string) => fetchAPI(`/api/market-data/fundamentals/${ticker}`);
export const getStockNews = (ticker: string) => fetchAPI(`/api/market-data/news/${ticker}`);
export const getMarketStatus = (forceRefresh = false) =>
  fetchAPI(`/api/market-data/market-status${forceRefresh ? "?force_refresh=true" : ""}`);
export const getMarketDataFreshness = (universe = "nifty100", period = "1y", interval = "1d") =>
  fetchAPI(`/api/market-data/freshness?universe=${encodeURIComponent(universe)}&period=${encodeURIComponent(period)}&interval=${encodeURIComponent(interval)}`);
export const refreshAllSymbols = (universe = "nifty100", period = "1y", forceRefresh = true, interval = "1d") =>
  fetchAPI(`/api/market-data/refresh-all?universe=${encodeURIComponent(universe)}&period=${encodeURIComponent(period)}&force_refresh=${forceRefresh}&interval=${encodeURIComponent(interval)}`, {
    method: "POST",
  });

// Analysis
export const runAnalysis = (data: {
  ticker: string;
  trade_date: string;
  analysts?: string[];
  max_debate_rounds?: number;
  max_risk_discuss_rounds?: number;
  output_language?: string;
}) => fetchAPI(`/api/analysis/run`, { method: "POST", body: JSON.stringify(data) });
export const getAnalysisResult = (taskId: string) => fetchAPI(`/api/analysis/${taskId}`);
export const getAnalysisHistory = (limit = 50) => fetchAPI(`/api/analysis/history/list?limit=${limit}`);
// Omit exit_price to mark the trade as open (no exit yet).
export const updatePnL = (taskId: string, data: { entry_price: number; exit_price?: number; reflect?: boolean }) =>
  fetchAPI(`/api/analysis/${taskId}/pnl`, { method: "PUT", body: JSON.stringify(data) });
export const getMemoryStats = () => fetchAPI(`/api/analysis/memory/stats`);

// Watchlist
export const getWatchlist = (live = false) =>
  fetchAPI(`/api/watchlist${live ? "?live=true" : ""}`);
export const addToWatchlist = (ticker: string) =>
  fetchAPI(`/api/watchlist`, { method: "POST", body: JSON.stringify({ ticker }) });
export const removeFromWatchlist = (ticker: string) =>
  fetchAPI(`/api/watchlist/${ticker}`, { method: "DELETE" });

// Config
export const getConfig = () => fetchAPI(`/api/config`);

// Application session. Credentials are supplied at runtime by the user and
// are never included in the client build or persisted by the frontend.
export type LoginCredentials = {
  username?: string;
  password?: string;
  secret?: string;
};
export type AuthStatus = { authenticated: boolean; csrf_token?: string | null };
export const login = (credentials: LoginCredentials | string) =>
  fetchAPI(`/api/auth/login`, {
    method: "POST",
    body: JSON.stringify(typeof credentials === "string" ? { secret: credentials } : credentials),
    timeoutMs: 15_000,
  });
export const logout = () => fetchAPI(`/api/auth/logout`, { method: "POST" });
export const getAuthStatus = (options?: { timeoutMs?: number; cacheTtlMs?: number }) =>
  fetchAPI<AuthStatus>(`/api/auth/status`, {
    timeoutMs: options?.timeoutMs ?? 8_000,
    cacheTtlMs: options?.cacheTtlMs,
  });

// Equity Portfolio Analysis
export const runEquityPortfolioReview = () =>
  fetchAPI(`/api/equity-portfolio/reviews`, { method: "POST" });
export const getLatestEquityPortfolioReview = () =>
  fetchAPI(`/api/equity-portfolio/reviews/latest`);
export const getEquityPortfolioReviewHistory = (limit = 30) =>
  fetchAPI(`/api/equity-portfolio/reviews?limit=${limit}`);
export const getEquityPortfolioReview = (reviewId: string) =>
  fetchAPI(`/api/equity-portfolio/reviews/${reviewId}`);
export const sendLatestEquityPortfolioReviewTelegram = () =>
  fetchAPI(`/api/equity-portfolio/reviews/latest/send-telegram`, { method: "POST" });
export const getTelegramStatus = () => fetchAPI(`/api/telegram/status`);
export const saveTelegramSettings = (data: {
  bot_token: string;
  chat_id: string;
  enabled?: boolean;
  commands_enabled?: boolean;
}) => fetchAPI(`/api/telegram/settings`, { method: "PUT", body: JSON.stringify(data) });
export const deleteTelegramSettings = () => fetchAPI(`/api/telegram/settings`, { method: "DELETE" });
export const sendTelegramTest = (text?: string) =>
  fetchAPI(`/api/telegram/test`, { method: "POST", body: JSON.stringify({ text: text || null }) });
export const pollTelegramCommands = () =>
  fetchAPI(`/api/telegram/commands/poll`, { method: "POST" });
export const sendTelegramDailyReport = () =>
  fetchAPI(`/api/telegram/daily-report`, { method: "POST" });

// Positions (local paper / portfolio store)
export const getPositions = () => fetchAPI(`/api/positions`);
export const addPosition = (data: {
  tradingsymbol: string;
  exchange?: string;
  quantity: number;
  average_price: number;
  last_price?: number | null;
  notes?: string | null;
}) => fetchAPI(`/api/positions`, { method: "POST", body: JSON.stringify(data) });
export const updatePosition = (exchange: string, symbol: string, data: {
  quantity?: number;
  average_price?: number;
  last_price?: number | null;
  notes?: string | null;
}) => fetchAPI(`/api/positions/${exchange}/${symbol}`, { method: "PUT", body: JSON.stringify(data) });
export const deletePosition = (exchange: string, symbol: string) =>
  fetchAPI(`/api/positions/${exchange}/${symbol}`, { method: "DELETE" });

// Settings — API Keys & LLM Config
export const getApiKeys = () => fetchAPI(`/api/settings/api-keys`);
export const saveApiKey = (provider: string, key: string) =>
  fetchAPI(`/api/settings/api-keys`, {
    method: "PUT",
    body: JSON.stringify({ provider, key }),
  });
export const deleteApiKey = (provider: string) =>
  fetchAPI(`/api/settings/api-keys/${provider}`, { method: "DELETE" });
export const testApiKey = (provider: string, key?: string) =>
  fetchAPI(`/api/settings/api-keys/test`, {
    method: "POST",
    body: JSON.stringify({ provider, key: key || null }),
  });
export const getLLMSettings = () => fetchAPI(`/api/settings/llm`);
export const saveLLMSettings = (data: { llm_provider?: string; deep_think_llm?: string; quick_think_llm?: string }) =>
  fetchAPI(`/api/settings/llm`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
export const getProviders = () => fetchAPI(`/api/settings/providers`);
export const getOllamaModels = () => fetchAPI(`/api/settings/ollama/models`);
export const getAIOpsSummary = (limit = 100) => fetchAPI(`/api/settings/ai-ops?limit=${limit}`);
export const updateAIOpsBudget = (data: {
  budget_limit_usd?: number;
  hard_stop_on_limit?: boolean;
  warn_at_pct?: number;
}) =>
  fetchAPI(`/api/settings/ai-ops/budget`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
export const resetAIOpsLedger = (newLimitUsd?: number) =>
  fetchAPI(
    `/api/settings/ai-ops/reset${newLimitUsd !== undefined ? `?new_limit_usd=${newLimitUsd}` : ""}`,
    { method: "DELETE" },
  );

// Learning Insights
export const getLearningInsights = () => fetchAPI(`/api/insights/`);

// Daily Verdict (synthesized trade-or-skip decision)
export const getDailyVerdict = (universe?: string) =>
  fetchAPI(`/api/daily-verdict/${universe ? `?universe=${encodeURIComponent(universe)}` : ""}`, { timeoutMs: 150000 });

// Concentration (Sector Exposure Tracker)
export const getConcentrationSummary = () => fetchAPI(`/api/concentration/summary`);
export const getConcentrationAllocation = (totalCapital = 500000) =>
  fetchAPI(`/api/concentration/allocation?total_capital=${totalCapital}`);
export const checkTickerConcentration = (ticker: string, positionValue = 50000, totalCapital = 500000) =>
  fetchAPI(`/api/concentration/check/${ticker}?position_value=${positionValue}&total_capital=${totalCapital}`);
export const getOpenPositions = () => fetchAPI(`/api/concentration/positions`);

// Calendar (Earnings + Economic Events)
export const getCalendarToday = () => fetchAPI(`/api/calendar/today`);
export const getCalendarUpcoming = (days = 7) => fetchAPI(`/api/calendar/upcoming?days=${days}`);
export const getCalendarForTicker = (ticker: string, days = 2) =>
  fetchAPI(`/api/calendar/ticker/${ticker}?days=${days}`);
export const refreshEarningsCalendar = (universe = "nifty100") =>
  fetchAPI(`/api/calendar/refresh-earnings?universe=${universe}`, { method: "POST" });

// FII/DII
export const getFiiDiiToday = (forceRefresh = false) =>
  fetchAPI(`/api/fii-dii/today${forceRefresh ? "?force_refresh=true" : ""}`);
export const getFiiDiiHistory = (days = 10) => fetchAPI(`/api/fii-dii/history?days=${days}`);
export const getFiiDiiBias = () => fetchAPI(`/api/fii-dii/bias`);
export const submitFiiDiiManual = (data: {
  date: string;
  fii_net: number;
  dii_net: number;
  fii_buy?: number;
  fii_sell?: number;
  dii_buy?: number;
  dii_sell?: number;
}) => fetchAPI(`/api/fii-dii/manual`, { method: "POST", body: JSON.stringify(data) });

// News Feed
export const getNewsFeed = (maxPerSource = 10, forceRefresh = false) =>
  fetchAPI(`/api/news/?max_per_source=${maxPerSource}${forceRefresh ? "&force_refresh=true" : ""}`);
export const getTickerNews = (ticker: string, maxItems = 15) => fetchAPI(`/api/news/ticker/${ticker}?max_items=${maxItems}`);
export const getNewsSources = () => fetchAPI(`/api/news/sources`);
export const saveNewsSources = (data: { rss_feeds?: unknown; yf_queries?: string[] }) =>
  fetchAPI(`/api/news/sources`, { method: "PUT", body: JSON.stringify(data) });

// Strategies
export const getSupportResistanceScan = (
  params: {
    universe?: string;
    period?: string;
    budget?: number;
    max_price?: number | null;
    max_dist_pct?: number | null;
    bottom_only?: boolean;
    sort_by?: string;
    order?: "asc" | "desc";
    verdict?: string;
    sector?: string;
    force_refresh?: boolean;
  } = {},
  signal?: AbortSignal,
) => {
  const qs = new URLSearchParams();
  if (params.universe) qs.set("universe", params.universe);
  if (params.period) qs.set("period", params.period);
  if (params.budget != null) qs.set("budget", String(params.budget));
  if (params.max_price != null && params.max_price > 0) qs.set("max_price", String(params.max_price));
  if (params.max_dist_pct != null && params.max_dist_pct > 0) qs.set("max_dist_pct", String(params.max_dist_pct));
  if (params.bottom_only) qs.set("bottom_only", "true");
  if (params.sort_by) qs.set("sort_by", params.sort_by);
  if (params.order) qs.set("order", params.order);
  if (params.verdict && params.verdict !== "ALL") qs.set("verdict", params.verdict);
  if (params.sector && params.sector !== "ALL") qs.set("sector", params.sector);
  if (params.force_refresh) qs.set("force_refresh", "true");
  const q = qs.toString();
  return fetchAPI(`/api/strategies/support-resistance/scan${q ? `?${q}` : ""}`, { timeoutMs: 150000, signal });
};
export const getSupportResistance = (ticker: string, period = "3mo", nLevels = 3, forceRefresh = false) =>
  fetchAPI(`/api/strategies/support-resistance/${ticker}?period=${period}&n_levels=${nLevels}${forceRefresh ? "&force_refresh=true" : ""}`);
export const getMonthlySeasonality = (ticker: string, years = 5, ytd = false) =>
  fetchAPI(`/api/strategies/cyclical/monthly/${ticker}?years=${years}&ytd=${ytd ? "true" : "false"}`);
export const getDayOfWeek = (ticker: string, months = 6, ytd = false) =>
  fetchAPI(`/api/strategies/cyclical/day-of-week/${ticker}?months=${months}&ytd=${ytd ? "true" : "false"}`);
export const getSectorRotation = (months = 3, ytd = false) =>
  fetchAPI(`/api/strategies/cyclical/sector-rotation?months=${months}&ytd=${ytd ? "true" : "false"}`, { timeoutMs: 90000 });
export const getSeasonalOpportunities = (universe = "nifty100_plus_csv", years = 5, month?: number) => {
  const q = new URLSearchParams({ universe, years: String(years) });
  if (month !== undefined) q.set("month", String(month));
  return fetchAPI(`/api/strategies/cyclical/opportunities?${q.toString()}`, { timeoutMs: 150000 });
};
export const backtestSeasonal = (ticker: string, buyMonths: string, sellMonths: string, years = 5) =>
  fetchAPI(
    `/api/strategies/cyclical/backtest-seasonal?ticker=${encodeURIComponent(ticker)}&buy_months=${encodeURIComponent(buyMonths)}&sell_months=${encodeURIComponent(sellMonths)}&years=${years}`,
    { method: "POST" },
  );
export const getQuantLabOverview = (universe = "unified", targetVolPct = 15, forceRefresh = false) =>
  fetchAPI(
    `/api/strategies/quant/overview?universe=${encodeURIComponent(universe)}&target_vol_pct=${targetVolPct}${forceRefresh ? "&force_refresh=true" : ""}`,
    { timeoutMs: 120000 },
  );
export const getQuantPairs = (
  universe = "unified",
  opts?: { sector?: string; symA?: string; symB?: string; forceRefresh?: boolean },
) => {
  const q = new URLSearchParams({ universe });
  if (opts?.sector) q.set("sector", opts.sector);
  if (opts?.symA) q.set("sym_a", opts.symA);
  if (opts?.symB) q.set("sym_b", opts.symB);
  if (opts?.forceRefresh) q.set("force_refresh", "true");
  return fetchAPI(`/api/strategies/quant/pairs?${q.toString()}`, { timeoutMs: 120000 });
};

// Simulation (Paper Trading + Historical Backtest)
export const openPaperTrade = (data: {
  ticker: string;
  source?: string;
  strategy?: string;
  signal?: string;
  timeframe?: "1d" | "2h" | "4h";
  score?: number;
  confidence?: string;
  success_probability?: number;
  triggered_signals?: object[];
  stop_loss?: number;
  target_1?: number;
  target_2?: number;
  quantity?: number;
  capital_inr?: number;
  notes?: string;
}) => fetchAPI(`/api/simulation/paper-trade`, { method: "POST", body: JSON.stringify(data) });

export const listPaperTrades = (status?: string) =>
  fetchAPI(`/api/simulation/paper-trades${status ? `?status=${status}` : ""}`);

export const refreshPaperTrades = () =>
  fetchAPI(`/api/simulation/paper-trades/refresh`, { method: "POST" });

export const getPaperTradingStats = () => fetchAPI(`/api/simulation/paper-trades/stats`);

export const deletePaperTrade = (tradeId: number) =>
  fetchAPI(`/api/simulation/paper-trades/${tradeId}`, { method: "DELETE" });

export const bulkDeletePaperTrades = (data: { ids?: number[]; status?: string }) =>
  fetchAPI(`/api/simulation/paper-trades/bulk-delete`, { method: "POST", body: JSON.stringify(data) });

export const closePaperTrade = (tradeId: number) =>
  fetchAPI(`/api/simulation/paper-trades/${tradeId}/close`, { method: "PUT" });

export const runRecommenderBacktest = (params: {
  universe?: string;
  start_date?: string;
  end_date?: string;
  interval_days?: number;
  interval?: "1d" | "2h" | "4h";
  sl_mode?: "atr" | "ob_anchored";
}) => {
  const q = new URLSearchParams();
  if (params.universe) q.set("universe", params.universe);
  if (params.start_date) q.set("start_date", params.start_date);
  if (params.end_date) q.set("end_date", params.end_date);
  if (params.interval_days) q.set("interval_days", String(params.interval_days));
  if (params.interval) q.set("interval", params.interval);
  if (params.sl_mode) q.set("sl_mode", params.sl_mode);
  return fetchAPI(`/api/simulation/recommender-backtest?${q.toString()}`, { method: "POST", timeoutMs: 120000 });
};

export const compareObVsAtrBacktest = (params: {
  universe?: string;
  start_date?: string;
  end_date?: string;
  interval_days?: number;
  interval?: "1d" | "2h" | "4h";
}) => {
  const q = new URLSearchParams();
  if (params.universe) q.set("universe", params.universe);
  if (params.start_date) q.set("start_date", params.start_date);
  if (params.end_date) q.set("end_date", params.end_date);
  if (params.interval_days) q.set("interval_days", String(params.interval_days));
  if (params.interval) q.set("interval", params.interval);
  return fetchAPI(`/api/simulation/compare-ob-sl?${q.toString()}`, { method: "POST", timeoutMs: 150000 });
};

export const getRecommenderBacktestResult = (runId: string) =>
  fetchAPI(`/api/simulation/recommender-backtest/${runId}`);

export const listRecommenderBacktests = () =>
  fetchAPI(`/api/simulation/recommender-backtest-history`);

export const getSimulationDecisionSummary = (params?: {
  universe?: string;
  backtest_run_id?: string | null;
  include_live_picks?: boolean;
}) => {
  const q = new URLSearchParams();
  if (params?.universe) q.set("universe", params.universe);
  if (params?.backtest_run_id) q.set("backtest_run_id", params.backtest_run_id);
  if (params?.include_live_picks) q.set("include_live_picks", "true");
  const qs = q.toString();
  return fetchAPI(`/api/simulation/decision-summary${qs ? `?${qs}` : ""}`);
};

export const runSimulationAIAdvisor = (data: {
  universe?: string;
  backtest_run_id?: string | null;
  question?: string | null;
  include_live_picks?: boolean;
  depth?: "quick" | "deep";
  web_grounding?: boolean;
}) =>
  fetchAPI(`/api/simulation/ai-advisor`, {
    method: "POST",
    body: JSON.stringify(data),
  });

// Recommendations
export const getRecommendations = (
  universe = "nifty100",
  minSignals = 2,
  forceRefresh = false,
  interval: "1d" | "2h" | "4h" = "1d",
  includeForming = true,
  signal?: AbortSignal,
  live = false,
) =>
  fetchAPI(
    `/api/recommend/?universe=${encodeURIComponent(universe)}&min_signals=${minSignals}&force_refresh=${forceRefresh}&interval=${encodeURIComponent(interval)}&include_forming=${includeForming}&live=${live}`,
    { timeoutMs: 150000, signal },
  );
export const analyzeRecommendation = (
  ticker: string,
  forceRefresh = false,
  interval: "1d" | "2h" | "4h" = "1d",
  includeForming = true,
) =>
  fetchAPI(
    `/api/recommend/stock/${ticker}?force_refresh=${forceRefresh}&interval=${encodeURIComponent(interval)}&include_forming=${includeForming}`,
  );

// Signal Performance (per-signal win rate + auto-tune)
export const getSignalPerformance = (
  windowDays = 90,
  source = "paper",
  backtestRunId?: string | null,
) => {
  const q = new URLSearchParams({ window_days: String(windowDays), source });
  if (backtestRunId) q.set("backtest_run_id", backtestRunId);
  return fetchAPI(`/api/signal-performance/?${q.toString()}`);
};
export const getActiveSignalWeights = () =>
  fetchAPI(`/api/signal-performance/active-weights`);
export const applySignalWeights = (
  windowDays = 90,
  onlyKeys?: string[],
  source = "paper",
  backtestRunId?: string | null,
) =>
  fetchAPI(`/api/signal-performance/apply`, {
    method: "POST",
    body: JSON.stringify({
      window_days: windowDays,
      only_keys: onlyKeys ?? null,
      source,
      backtest_run_id: backtestRunId ?? null,
    }),
  });
export const resetSignalWeights = () =>
  fetchAPI(`/api/signal-performance/reset`, { method: "POST" });
export const backfillBacktestSignals = (runId?: string | null) => {
  const q = new URLSearchParams();
  if (runId) q.set("run_id", runId);
  const qs = q.toString();
  return fetchAPI(`/api/signal-performance/backfill-backtest${qs ? `?${qs}` : ""}`, {
    method: "POST",
  });
};

// Tier 4.1: per-regime conditional weights
export const getRegimeWeightSuggestions = (
  windowDays = 180,
  source = "paper",
  backtestRunId?: string | null,
) => {
  const q = new URLSearchParams({ window_days: String(windowDays), source });
  if (backtestRunId) q.set("backtest_run_id", backtestRunId);
  return fetchAPI(`/api/signal-performance/regime-suggestions?${q.toString()}`);
};
export const getActiveRegimeWeights = () =>
  fetchAPI(`/api/signal-performance/regime-active`);
export const applyRegimeWeights = (
  windowDays = 180,
  onlyRegimes?: string[],
  source = "paper",
  backtestRunId?: string | null,
) =>
  fetchAPI(`/api/signal-performance/regime-apply`, {
    method: "POST",
    body: JSON.stringify({
      window_days: windowDays,
      only_regimes: onlyRegimes ?? null,
      source,
      backtest_run_id: backtestRunId ?? null,
    }),
  });
export const resetRegimeWeights = () =>
  fetchAPI(`/api/signal-performance/regime-reset`, { method: "POST" });

// Market Regime (Bull/Bear/Sideways/High-Vol classifier)
export const getCurrentRegime = () => fetchAPI(`/api/regime/current`);
export const backfillTradeRegimes = () =>
  fetchAPI(`/api/regime/backfill-trades`, { method: "POST" });
export const getSignalPerformanceByRegime = (
  windowDays = 180,
  source = "paper",
  backtestRunId?: string | null,
) => {
  const q = new URLSearchParams({ window_days: String(windowDays), source });
  if (backtestRunId) q.set("backtest_run_id", backtestRunId);
  return fetchAPI(`/api/regime/signal-performance?${q.toString()}`);
};

// Memory admin (Tier 4.2 — pruning & decay for BM25 agent memory)
export const listMemories = () => fetchAPI(`/api/memory/`);
export const getMemoryEntries = (name: string) => fetchAPI(`/api/memory/${name}/entries`);
export const pruneMemory = (
  name: string,
  args: { max_age_days?: number; min_hits?: number; min_decay?: number; dry_run?: boolean },
) => fetchAPI(`/api/memory/${name}/prune`, { method: "POST", body: JSON.stringify(args) });
export const pruneAllMemories = (
  args: { max_age_days?: number; min_hits?: number; min_decay?: number; dry_run?: boolean },
) => fetchAPI(`/api/memory/prune-all`, { method: "POST", body: JSON.stringify(args) });
export const deleteMemoryEntry = (name: string, index: number) =>
  fetchAPI(`/api/memory/${name}/entry/${index}`, { method: "DELETE" });

// Shadow Trades (counterfactual: every STRONG BUY auto-tracked, regardless of user action)
export const listShadowTrades = (windowDays = 90, onlyRipe = false) =>
  fetchAPI(`/api/shadow-trades/?window_days=${windowDays}&only_ripe=${onlyRipe}`);
export const getShadowComparison = (windowDays = 90) =>
  fetchAPI(`/api/shadow-trades/comparison?window_days=${windowDays}`);
export const refreshShadowTrades = () =>
  fetchAPI(`/api/shadow-trades/refresh`, { method: "POST" });

// Confidence Calibration (Brier score — is the recommender's stated probability honest?)
export const getConfidenceCalibration = (
  windowDays = 180,
  source = "paper",
  backtestRunId?: string | null,
  horizonDays = 5,
) => {
  const q = new URLSearchParams({
    window_days: String(windowDays),
    source,
    horizon_days: String(horizonDays),
  });
  if (backtestRunId) q.set("backtest_run_id", backtestRunId);
  return fetchAPI(`/api/signal-performance/confidence-calibration?${q.toString()}`);
};

// Verdict Calibration (does the daily verdict actually predict Nifty?)
export const getVerdictCalibration = (windowDays = 90) =>
  fetchAPI(`/api/signal-performance/verdict-calibration?window_days=${windowDays}`);
export const forceSnapshotVerdict = () =>
  fetchAPI(`/api/signal-performance/verdict-calibration/snapshot`, { method: "POST" });
export const backfillVerdictOutcomes = () =>
  fetchAPI(`/api/signal-performance/verdict-calibration/backfill`, { method: "POST" });

// Performance
export const getPerformanceAll = (universe = "nifty50", lookbackDays = 60) =>
  fetchAPI(`/api/performance/all?universe=${universe}&lookback_days=${lookbackDays}`, { timeoutMs: 120000 });
export const getForwardTestStatus = (limit = 100) =>
  fetchAPI(`/api/performance/forward/status?limit=${limit}`);
export const updateForwardTestConfig = (data: Record<string, unknown>) =>
  fetchAPI(`/api/performance/forward/config`, { method: "PUT", body: JSON.stringify(data) });
export const runForwardTestNow = (universe?: string, forceRefresh = false) =>
  fetchAPI(
    `/api/performance/forward/run?${universe ? `universe=${encodeURIComponent(universe)}&` : ""}force_refresh=${forceRefresh}`,
    { method: "POST" },
  );
export const closeForwardTestTrade = (tradeId: number) =>
  fetchAPI(`/api/performance/forward/trades/${tradeId}/close`, { method: "POST" });
export const resetForwardTestLedger = () =>
  fetchAPI(`/api/performance/forward/reset`, { method: "DELETE" });
export const getForwardPlugins = (forceReload = false) =>
  fetchAPI(`/api/performance/forward/plugins?force_reload=${forceReload ? "true" : "false"}`);
export const promoteForwardStrategy = (data: {
  strategy: string;
  armed: boolean;
  broker?: string;
  hard_cap_inr?: number;
  sandbox_only?: boolean;
}) => fetchAPI(`/api/performance/forward/live-promote`, { method: "POST", body: JSON.stringify(data) });
export const updateForwardMasterLock = (data: {
  master_live_unlocked?: boolean;
  sandbox_only?: boolean;
  hard_global_cap_inr?: number;
}) => fetchAPI(`/api/performance/forward/master-lock`, { method: "POST", body: JSON.stringify(data) });
export const toggleForwardKillSwitch = (engaged: boolean) =>
  fetchAPI(`/api/performance/forward/kill`, { method: "POST", body: JSON.stringify({ engaged }) });

// Scanner
export const startScan = (data: {
  universe?: string;
  strategies?: string[];
  gap_threshold?: number;
  volume_multiplier?: number;
  breakout_lookback?: number;
}) => fetchAPI(`/api/auto-scanner/threshold-scan`, { method: "POST", body: JSON.stringify(data) });

// Universes & Sector CSV Catalog (/api/universes)
export const getScannerUniverses = () => fetchAPI(`/api/universes/`);
export const getMasterUniverse = () => fetchAPI(`/api/universes/master`);
export const getSwingMovers = (params?: {
  universe?: string;
  preset?: "all" | "liquid" | "whipsaw";
  sort_by?: string;
  min_turnover_cr?: number;
  min_days_2pct?: number;
  min_atr_pct?: number;
  min_flip_rate?: number;
  limit?: number;
  force_refresh?: boolean;
}) => {
  const qs = new URLSearchParams();
  if (params?.universe) qs.set("universe", params.universe);
  if (params?.preset) qs.set("preset", params.preset);
  if (params?.sort_by) qs.set("sort_by", params.sort_by);
  if (params?.min_turnover_cr !== undefined) qs.set("min_turnover_cr", String(params.min_turnover_cr));
  if (params?.min_days_2pct !== undefined) qs.set("min_days_2pct", String(params.min_days_2pct));
  if (params?.min_atr_pct !== undefined) qs.set("min_atr_pct", String(params.min_atr_pct));
  if (params?.min_flip_rate !== undefined) qs.set("min_flip_rate", String(params.min_flip_rate));
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.force_refresh) qs.set("force_refresh", "true");
  const suffix = qs.toString();
  return fetchAPI(`/api/universes/swing-movers${suffix ? `?${suffix}` : ""}`, { timeoutMs: 120000 });
};
export const getSymbolSwingHistory = (symbol: string, forceRefresh = false) =>
  fetchAPI(
    `/api/universes/swing-history/${encodeURIComponent(symbol)}${forceRefresh ? "?force_refresh=true" : ""}`,
  );
export const getSectorUniverses = () => fetchAPI(`/api/universes/sectors`);
export const getSectorUniverseDetail = (slug: string) =>
  fetchAPI(`/api/universes/sectors/${encodeURIComponent(slug)}`);
export const validateCustomUniverseCsv = (csv_text: string) =>
  fetchAPI(`/api/universes/validate`, { method: "POST", body: JSON.stringify({ csv_text }) });
export const upsertCustomUniverse = (data: { name: string; csv_text?: string; symbols?: string[]; slug?: string }) =>
  fetchAPI(`/api/universes/custom`, { method: "POST", body: JSON.stringify(data) });
export const deleteCustomUniverse = (slug: string) =>
  fetchAPI(`/api/universes/custom/${encodeURIComponent(slug)}`, { method: "DELETE" });

// Unified 4-Gate Decision Desk
export const getDecisionBoard = (
  universe = "unified",
  budget = 50000,
  forceRefresh = false,
) => {
  const q = new URLSearchParams({
    universe,
    budget: String(budget),
    ...(forceRefresh ? { force_refresh: "true" } : {}),
  });
  return fetchAPI(`/api/decision/board?${q.toString()}`, { timeoutMs: 60000 });
};

export const getSymbolDecision = (
  symbol: string,
  universe = "unified",
  budget = 50000,
  forceRefresh = false,
) => {
  const q = new URLSearchParams({
    universe,
    budget: String(budget),
    ...(forceRefresh ? { force_refresh: "true" } : {}),
  });
  return fetchAPI(`/api/decision/symbol/${encodeURIComponent(symbol)}?${q.toString()}`, { timeoutMs: 30000 });
};

// WebSocket
export function connectAnalysisWS<T = unknown>(taskId: string, onEvent: (event: T) => void): WebSocket {
  const wsBase = getWebSocketBase();
  const ws = new WebSocket(`${wsBase}/api/analysis/ws/${taskId}`);
  ws.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data) as T;
      onEvent(data);
    } catch {}
  };
  ws.onerror = () => notifyWebSocketUnavailable();
  ws.onclose = (event) => {
    if (event.code === 1008 || event.code === 4401) notifyAuthRequired();
  };
  return ws;
}

// Cash Equity Advance Move Predictor (/api/predictor)
export const getSwingPrediction = (symbol: string, forceRefresh = false) =>
  fetchAPI(`/api/predictor/symbol/${encodeURIComponent(symbol)}${forceRefresh ? "?force_refresh=true" : ""}`);

export const getSwingScorecard = () =>
  fetchAPI(`/api/predictor/scorecard`);

export const trainSwingModel = () =>
  fetchAPI(`/api/predictor/train`, {
    method: "POST",
    body: JSON.stringify({}),
    timeoutMs: 120000,
  });

export const getSwingTopSetups = (universe = "nifty100_plus_csv", limit = 10) =>
  fetchAPI(
    `/api/predictor/top-setups?universe=${encodeURIComponent(universe)}&limit=${limit}`,
    { timeoutMs: 150000 },
  );

export const getSymbolSignalAudit = (
  symbol: string,
  params?: { horizon?: 5 | 10 | 20; mode?: "trades" | "all_bars"; forceRefresh?: boolean },
) => {
  const qs = new URLSearchParams();
  if (params?.horizon) qs.set("horizon", String(params.horizon));
  if (params?.mode) qs.set("mode", params.mode);
  if (params?.forceRefresh) qs.set("force_refresh", "true");
  const suffix = qs.toString();
  return fetchAPI(
    `/api/predictor/symbol-audit/${encodeURIComponent(symbol)}${suffix ? `?${suffix}` : ""}`,
    { timeoutMs: 120000 },
  );
};

export const getUniverseSignalAudit = (params?: {
  universe?: string;
  horizon?: 5 | 10 | 20;
  mode?: "trades" | "all_bars";
  forceRefresh?: boolean;
}) => {
  const qs = new URLSearchParams();
  if (params?.universe) qs.set("universe", params.universe);
  if (params?.horizon) qs.set("horizon", String(params.horizon));
  if (params?.mode) qs.set("mode", params.mode);
  if (params?.forceRefresh) qs.set("force_refresh", "true");
  const suffix = qs.toString();
  return fetchAPI(`/api/predictor/universe-audit${suffix ? `?${suffix}` : ""}`, {
    timeoutMs: 180000,
  });
};

export const getUnifiedQuantSymbol = (
  symbol: string,
  params?: { horizon?: 5 | 10 | 20; mode?: "trades" | "all_bars"; forceRefresh?: boolean },
) => {
  const qs = new URLSearchParams();
  if (params?.horizon) qs.set("horizon", String(params.horizon));
  if (params?.mode) qs.set("mode", params.mode);
  if (params?.forceRefresh) qs.set("force_refresh", "true");
  const suffix = qs.toString();
  return fetchAPI(
    `/api/predictor/unified/${encodeURIComponent(symbol)}${suffix ? `?${suffix}` : ""}`,
    { timeoutMs: 120000 },
  );
};

export const getQuantAiVerdict = (
  symbol: string,
  params?: { depth?: "quick" | "deep"; question?: string },
) => {
  const qs = new URLSearchParams();
  if (params?.depth) qs.set("depth", params.depth);
  if (params?.question) qs.set("question", params.question);
  const suffix = qs.toString();
  return fetchAPI(
    `/api/predictor/ai-verdict/${encodeURIComponent(symbol)}${suffix ? `?${suffix}` : ""}`,
    { method: "POST", body: JSON.stringify({}), timeoutMs: 90000 },
  );
};

// AquaPro Protection, Technicals, AI Council & Savings (/api/aquapro)
export const evaluateAquaProProtection = (data: {
  symbol: string;
  avg_buy?: number;
  quantity?: number;
  use_ai_council?: boolean;
  enforce_hard_stop?: boolean;
  hard_stop_loss_pct?: number;
}) => fetchAPI(`/api/aquapro/protection/evaluate`, { method: "POST", body: JSON.stringify(data) });

export const computeAquaProPositionSize = (data: {
  symbol?: string;
  capital_inr: number;
  risk_pct: number;
  entry_price: number;
  stop_loss_price: number;
  target_price?: number;
  direction?: string;
  max_position_pct?: number;
  max_portfolio_heat_pct?: number;
}) => fetchAPI(`/api/aquapro/risk/position-size`, { method: "POST", body: JSON.stringify(data) });

export const getAquaProPortfolioProtection = () =>
  fetchAPI(`/api/aquapro/protection/portfolio`);

export const getAquaProCouncilWeights = () =>
  fetchAPI(`/api/aquapro/council/weights`);

export const getAquaProSavings = () =>
  fetchAPI(`/api/aquapro/savings`);

export const sweepAquaProSavings = (data: {
  symbol: string;
  realized_profit_inr: number;
  notes?: string;
}) => fetchAPI(`/api/aquapro/savings/sweep`, { method: "POST", body: JSON.stringify(data) });

// DhanHQ v2 APIs (Auth, 5 New Data APIs, Read-Only Sync, CAS Live Feed)
export const getDhanStatus = () => fetchAPI(`/api/dhan/status`);

export const saveDhanCredentials = (data: {
  client_id?: string;
  access_token?: string;
  auth_mode?: string;
  api_key?: string;
  api_secret?: string;
  pin?: string;
  totp_secret?: string;
}) => fetchAPI(`/api/dhan/credentials`, { method: "POST", body: JSON.stringify(data) });

export const authDhanTotp = (data: { totp_code?: string; pin?: string; client_id?: string }) =>
  fetchAPI(`/api/dhan/auth/totp`, { method: "POST", body: JSON.stringify(data) });

export const startDhanConsent = (data: { client_id?: string; api_key?: string; api_secret?: string }) =>
  fetchAPI(`/api/dhan/auth/consent/start`, { method: "POST", body: JSON.stringify(data) });

export const consumeDhanConsent = (data: { token_id: string; client_id?: string; api_key?: string; api_secret?: string }) =>
  fetchAPI(`/api/dhan/auth/consent/consume`, { method: "POST", body: JSON.stringify(data) });

export const renewDhanToken = () => fetchAPI(`/api/dhan/auth/renew`, { method: "POST", body: JSON.stringify({}) });

export const getDhanCompanyInfo = (symbol: string) =>
  fetchAPI(`/api/dhan/company-info/${encodeURIComponent(symbol)}`);

export const getDhanTechnicals = (symbol: string, timeframe = "D") =>
  fetchAPI(`/api/dhan/technicals/${encodeURIComponent(symbol)}?timeframe=${encodeURIComponent(timeframe)}`);

export const getDhanMarketMovers = (data: {
  exchange_segment?: string;
  instrument?: string | string[];
  category?: string;
  expiry?: string;
  universe?: string;
  limit?: number;
}) => fetchAPI(`/api/dhan/market-movers`, { method: "POST", body: JSON.stringify(data) });

export const getDhanNews = (data: {
  categories?: string[];
  limit?: number;
  universe?: string;
  stock_symbols?: string[];
}) => fetchAPI(`/api/dhan/news`, { method: "POST", body: JSON.stringify(data) });

export const syncDhanPositions = () => fetchAPI(`/api/dhan/positions/sync`, { method: "POST", body: JSON.stringify({}) });

export const getCasStatus = () => fetchAPI(`/api/dhan/cas/status`);
export const startCasFeed = (symbols: string[], universe?: string) =>
  fetchAPI(`/api/dhan/cas/start`, {
    method: "POST",
    body: JSON.stringify(universe ? { symbols, universe } : { symbols }),
  });
export const stopCasFeed = () => fetchAPI(`/api/dhan/cas/stop`, { method: "POST", body: JSON.stringify({}) });

// DhanHQ v2 Automated Daily Sell Orders
export const getDhanAutoSellOverview = (live = true) =>
  fetchAPI(`/api/dhan/auto-sell/overview?live=${live ? "true" : "false"}`);

export const saveDhanAutoSellConfig = (data: {
  enabled?: boolean;
  dry_run?: boolean;
  execution_time_ist?: string;
  amo_time_ist?: string;
  telegram_alerts?: boolean;
}) => fetchAPI(`/api/dhan/auto-sell/config`, { method: "POST", body: JSON.stringify(data) });

export const createDhanAutoSellRule = (data: {
  broker?: "DHAN" | "KITE";
  symbol: string;
  exchange_segment?: string;
  qty_mode: "ALL" | "PERCENT" | "FIXED";
  qty_value: number;
  limit_price: number;
  order_timing: "MARKET_OPEN_DAY" | "AMO" | "GTT";
  priority?: number;
  enabled?: boolean;
  notes?: string;
}) => fetchAPI(`/api/dhan/auto-sell/rules`, { method: "POST", body: JSON.stringify(data) });

export const updateDhanAutoSellRule = (
  ruleId: number,
  data: {
    broker?: "DHAN" | "KITE";
    symbol?: string;
    exchange_segment?: string;
    qty_mode?: "ALL" | "PERCENT" | "FIXED";
    qty_value?: number;
    limit_price?: number;
    order_timing?: "MARKET_OPEN_DAY" | "AMO" | "GTT";
    priority?: number;
    enabled?: boolean;
    notes?: string;
  },
) => fetchAPI(`/api/dhan/auto-sell/rules/${ruleId}`, { method: "PUT", body: JSON.stringify(data) });

export const deleteDhanAutoSellRule = (ruleId: number) =>
  fetchAPI(`/api/dhan/auto-sell/rules/${ruleId}`, { method: "DELETE" });

export const executeDhanAutoSell = (data: {
  dry_run: boolean;
  timing_filter?: string;
  broker_filter?: string;
  rule_ids?: number[];
}) => fetchAPI(`/api/dhan/auto-sell/execute`, { method: "POST", body: JSON.stringify(data) });

export const cancelDhanOrder = (orderId: string, broker = "DHAN", variety = "regular") =>
  fetchAPI(
    `/api/dhan/auto-sell/orders/${encodeURIComponent(orderId)}/cancel?broker=${encodeURIComponent(broker)}&variety=${encodeURIComponent(variety)}`,
    {
      method: "POST",
      body: JSON.stringify({}),
    },
  );

export const checkDhanEdis = (symbol?: string) =>
  fetchAPI(`/api/dhan/auto-sell/edis/check${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`);

export const generateDhanEdisForm = (symbol: string) =>
  fetchAPI(`/api/dhan/auto-sell/edis/form`, {
    method: "POST",
    body: JSON.stringify({ symbol }),
  });

// Zerodha Kite Connect v3 (Read-Only OAuth Session & Portfolio Sync)
export const getKiteStatus = () => fetchAPI(`/api/kite/status`);

export const saveKiteCredentials = (data: {
  api_key?: string;
  api_secret?: string;
  user_id?: string;
  client_id?: string;
  access_token?: string;
}) => fetchAPI(`/api/kite/credentials`, { method: "POST", body: JSON.stringify(data) });

export const getKiteLoginUrl = () => fetchAPI(`/api/kite/login-url`);

export const createKiteSession = (data: {
  request_token: string;
  api_key?: string;
  api_secret?: string;
  user_id?: string;
  client_id?: string;
}) => fetchAPI(`/api/kite/session`, { method: "POST", body: JSON.stringify(data) });

export const disconnectKiteSession = () => fetchAPI(`/api/kite/session`, { method: "DELETE" });

export const syncKitePositions = () => fetchAPI(`/api/kite/positions/sync`, { method: "POST", body: JSON.stringify({}) });

export const executePendingKiteAutoSell = () =>
  fetchAPI(`/api/kite/execute-pending`, { method: "POST", body: JSON.stringify({}) });

export const refreshPortfolioLive = () =>
  fetchAPI(`/api/positions/refresh-prices`, { method: "POST", body: JSON.stringify({}) });

// Zero-AI Auto-Scanner Loop & Next-Day Paper Order Queue
export const getAutoScannerStatus = (universe?: string) => {
  const qs = new URLSearchParams();
  if (universe) qs.set("universe", universe);
  const query = qs.toString();
  return fetchAPI(`/api/auto-scanner/status${query ? `?${query}` : ""}`);
};
export const saveAutoScannerConfig = (data: {
  enabled?: boolean;
  universe?: string;
  interval_minutes?: number;
  min_signals?: number;
  telegram_alerts?: boolean;
  auto_stage_short_term_n?: number;
  auto_stage_long_term_n?: number;
  default_quantity?: number;
}) => fetchAPI(`/api/auto-scanner/config`, { method: "PUT", body: JSON.stringify(data) });
export const runAutoScannerNow = (universe?: string, minSignals?: number, forceRefresh = true) => {
  const qs = new URLSearchParams();
  if (universe) qs.set("universe", universe);
  if (minSignals != null) qs.set("min_signals", String(minSignals));
  qs.set("force_refresh", String(forceRefresh));
  return fetchAPI(`/api/auto-scanner/run-now?${qs.toString()}`, { method: "POST" });
};
export const getAutoScanAlerts = (horizon?: "SHORT_TERM" | "LONG_TERM", limit = 30, universe?: string) => {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (horizon) qs.set("horizon", horizon);
  if (universe) qs.set("universe", universe);
  return fetchAPI(`/api/auto-scanner/alerts?${qs.toString()}`);
};
export const getStagedPaperOrders = (status?: string) =>
  fetchAPI(`/api/auto-scanner/orders${status ? `?status=${encodeURIComponent(status)}` : ""}`);
export const stagePaperOrder = (data: {
  ticker: string;
  horizon?: "SHORT_TERM" | "LONG_TERM";
  order_type?: "LIMIT" | "MARKET_OPEN";
  limit_price?: number;
  quantity?: number;
  stop_loss?: number;
  target_price?: number;
  source?: string;
  notes?: string;
}) => fetchAPI(`/api/auto-scanner/orders`, { method: "POST", body: JSON.stringify(data) });
export const processStagedPaperOrders = (forceFill = false) =>
  fetchAPI(`/api/auto-scanner/orders/process?force_fill=${forceFill}`, { method: "POST" });
export const cancelStagedPaperOrder = (orderId: number) =>
  fetchAPI(`/api/auto-scanner/orders/${orderId}`, { method: "DELETE" });

// Order Blocks & Flow Confluence Terminal (Dhan + Optional Tredye)
export interface OrderBlockTerminalParams {
  universe?: string;
  interval?: "15m" | "1h" | "4h" | "1d";
  sort?: "SETUP_SCORE" | "MAX_GAINS" | "FLOW_SCORE";
  side?: "ALL" | "BULL" | "BEAR";
  sector?: string;
  min_agree?: number;
  min_quality?: number;
  top_n?: number;
  force_refresh?: boolean;
  use_tredye?: boolean;
}

export const getOrderBlockTerminal = (
  params: OrderBlockTerminalParams = {},
  signal?: AbortSignal,
) => {
  const qs = new URLSearchParams();
  if (params.universe) qs.set("universe", params.universe);
  if (params.interval) qs.set("interval", params.interval);
  if (params.sort) qs.set("sort", params.sort);
  if (params.side) qs.set("side", params.side);
  if (params.sector && params.sector !== "ALL") qs.set("sector", params.sector);
  if (params.min_agree != null && params.min_agree > 0) qs.set("min_agree", String(params.min_agree));
  if (params.min_quality != null && params.min_quality > 0) qs.set("min_quality", String(params.min_quality));
  if (params.top_n != null) qs.set("top_n", String(params.top_n));
  if (params.force_refresh) qs.set("force_refresh", "true");
  if (params.use_tredye === false) qs.set("use_tredye", "false");
  const q = qs.toString();
  return fetchAPI(`/api/orderblocks/terminal${q ? `?${q}` : ""}`, { timeoutMs: 150000, signal });
};

export const getTredyeStatus = () => fetchAPI(`/api/orderblocks/tredye-status`);

export const saveTredyeConfig = (data: {
  email?: string;
  password?: string;
  cookie?: string;
  enabled?: boolean;
}) => fetchAPI(`/api/orderblocks/tredye-config`, { method: "POST", body: JSON.stringify(data) });

export const deleteTredyeConfig = () => fetchAPI(`/api/orderblocks/tredye-config`, { method: "DELETE" });

export const testTredyeConnection = () =>
  fetchAPI(`/api/orderblocks/tredye-test`, { method: "POST", body: JSON.stringify({}) });

// Sector Radar RRG Rotation, Breadth & Intra-Sector Move Predictor
export const getSectorRadar = (forceRefresh = false) =>
  fetchAPI(`/api/strategies/sector-radar${forceRefresh ? "?force_refresh=true" : ""}`, { timeoutMs: 90000 });

export const getSectorRadarDrilldown = (sectorSlug: string, forceRefresh = false) =>
  fetchAPI(
    `/api/strategies/sector-radar/${encodeURIComponent(sectorSlug)}${forceRefresh ? "?force_refresh=true" : ""}`,
    { timeoutMs: 90000 },
  );

// ChartDesk (/cview) APIs — Live DhanHQ v2 WS + Drawings, Alerts, Journal, Layouts
export const getCViewStatus = () => fetchAPI(`/api/cview/status`);
export const getCViewSnapshot = (symbols: string[]) =>
  fetchAPI(`/api/cview/snapshot?symbols=${encodeURIComponent(symbols.join(","))}`);
export const getCViewDrawings = (symbol: string) =>
  fetchAPI(`/api/cview/drawings/${encodeURIComponent(symbol)}`);
export const saveCViewDrawing = (
  symbol: string,
  payload: { id?: string; tool: string; data: Record<string, unknown>; color: string; label?: string },
) => fetchAPI(`/api/cview/drawings/${encodeURIComponent(symbol)}`, { method: "POST", body: JSON.stringify(payload) });
export const deleteCViewDrawing = (symbol: string, id: string) =>
  fetchAPI(`/api/cview/drawings/${encodeURIComponent(symbol)}/${encodeURIComponent(id)}`, { method: "DELETE" });
export const clearCViewDrawings = (symbol: string) =>
  fetchAPI(`/api/cview/drawings/${encodeURIComponent(symbol)}`, { method: "DELETE" });
export const getCViewAlerts = (symbol?: string) =>
  fetchAPI(`/api/cview/alerts${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`);
export const createCViewAlert = (payload: {
  symbol: string;
  condition: "ABOVE" | "BELOW";
  target_price: number;
  note?: string;
  notify_telegram?: boolean;
}) => fetchAPI(`/api/cview/alerts`, { method: "POST", body: JSON.stringify(payload) });
export const updateCViewAlert = (id: number, payload: { active?: boolean; target_price?: number; note?: string }) =>
  fetchAPI(`/api/cview/alerts/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
export const deleteCViewAlert = (id: number) =>
  fetchAPI(`/api/cview/alerts/${id}`, { method: "DELETE" });
export const getCViewJournal = (symbol?: string) =>
  fetchAPI(`/api/cview/journal${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`);
export const createCViewJournal = (payload: {
  symbol: string;
  side: "BUY" | "SELL" | "LONG" | "SHORT";
  entry_price?: number | null;
  exit_price?: number | null;
  qty?: number | null;
  tag?: string;
  notes?: string;
  trade_date?: string;
}) => fetchAPI(`/api/cview/journal`, { method: "POST", body: JSON.stringify(payload) });
export const deleteCViewJournal = (id: number) =>
  fetchAPI(`/api/cview/journal/${id}`, { method: "DELETE" });
export const getCViewLayouts = () => fetchAPI(`/api/cview/layouts`);
export const saveCViewLayout = (name: string, layout: Record<string, unknown>) =>
  fetchAPI(`/api/cview/layouts`, { method: "POST", body: JSON.stringify({ name, layout }) });
export const deleteCViewLayout = (id: number) =>
  fetchAPI(`/api/cview/layouts/${id}`, { method: "DELETE" });
export const getCViewWebSocketUrl = (): string => `${getWebSocketBase()}/api/cview/ws`;

// Footprint / Order Flow APIs (openalgo-charts + DhanHQ v2 Full Packet)
export interface FootprintCellDTO {
  price: number;
  bidVol: number;
  askVol: number;
}
export interface FootprintBarDTO {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  bidVol: number;
  askVol: number;
  delta: number;
  minDelta?: number;
  maxDelta?: number;
  tradeCount?: number;
  rowSize?: number;
  cells: FootprintCellDTO[];
  source?: string;
}
export interface FootprintOhlcvDTO {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}
export interface FootprintTapeItemDTO {
  time: number;
  price: number;
  qty: number;
  side: "bid" | "ask";
  bid: number | null;
  ask: number | null;
  source: string;
}
export interface FootprintStatusDTO {
  started: boolean;
  market_open: boolean;
  dhan_ws_mode: string;
  dhan_ws_connected: boolean;
  subscribed_symbols: string[];
  ticks_processed: number;
  trades_classified: number;
  in_memory_bars: number;
  persisted_bars: number;
  last_error: string;
}
export interface FootprintAnalysisDTO {
  available: boolean;
  ohlcv_estimate?: boolean;
  reason?: string;
  signal: "STRONG BUY" | "BUY" | "NEUTRAL" | "SELL" | "STRONG SELL";
  score_adjustment: number;
  delta?: number;
  delta_pct?: number;
  total_bid_vol?: number;
  total_ask_vol?: number;
  total_vol?: number;
  poc: number | null;
  vah: number | null;
  val: number | null;
  buy_imbalances?: number;
  sell_imbalances?: number;
  absorption?: "buy" | "sell" | null;
  divergence?: "bullish" | "bearish" | null;
  cvd_trend?: "UP" | "DOWN" | "FLAT";
  headline?: string;
  bullets: string[];
}
export interface FootprintDomLevelDTO {
  price: number;
  qty: number;
  orders: number;
  pct: number;
}
export interface FootprintDomDTO {
  symbol: string;
  ltp: number;
  time: number;
  source: string;
  bids: FootprintDomLevelDTO[];
  asks: FootprintDomLevelDTO[];
  total_bid_qty: number;
  total_ask_qty: number;
  imbalance_ratio: number;
  spread: number;
  spread_bps: number;
  liquidity_bias: "BUY WALL" | "SELL WALL" | "BALANCED" | "WAITING";
}
export interface FootprintCvdPointDTO {
  time: number;
  delta: number;
  cvd: number;
  deltaPct: number;
  volume: number;
  divergence: boolean;
}
export interface FootprintBarsResponse {
  symbol: string;
  timeframe: "1m" | "5m" | "15m";
  row_size: number;
  estimated_row_size?: number;
  data_mode: "live_recorded" | "hybrid" | "estimated_ohlcv" | "ohlcv_fallback";
  recording: boolean;
  market_open: boolean;
  ohlcv: FootprintOhlcvDTO[];
  footprint: FootprintBarDTO[];
  estimated_footprint?: FootprintBarDTO[];
  cvd_series?: FootprintCvdPointDTO[];
  dom?: FootprintDomDTO;
  tape: FootprintTapeItemDTO[];
  analysis?: FootprintAnalysisDTO;
  summary: {
    footprint_bars: number;
    estimated_bars?: number;
    ohlcv_bars: number;
    total_bid_vol: number;
    total_ask_vol: number;
    total_delta: number;
    total_trades: number;
  };
  status: FootprintStatusDTO;
}

export const getFootprintStatus = () => fetchAPI<FootprintStatusDTO>(`/api/footprint/status`);
export const getFootprintBars = (
  symbol: string,
  timeframe: "1m" | "5m" | "15m" = "5m",
  limit = 400,
  rowSize?: number,
  period: "2d" | "5d" | "1mo" = "5d",
) => {
  const qs = new URLSearchParams({ symbol, timeframe, limit: String(limit), period });
  if (rowSize && rowSize > 0) qs.set("row_size", String(rowSize));
  return fetchAPI<FootprintBarsResponse>(`/api/footprint/bars?${qs.toString()}`);
};
export const subscribeFootprint = (symbols: string[]) =>
  fetchAPI<{ ok: boolean; subscribed_symbols: string[]; status: FootprintStatusDTO }>(
    `/api/footprint/subscribe`,
    { method: "POST", body: JSON.stringify({ symbols }) },
  );
export const unsubscribeFootprint = (symbols: string[]) =>
  fetchAPI<{ ok: boolean; subscribed_symbols: string[]; status: FootprintStatusDTO }>(
    `/api/footprint/unsubscribe`,
    { method: "POST", body: JSON.stringify({ symbols }) },
  );

// NSE ETF Research & Comparison APIs
export interface EtfRowDTO {
  symbol: string;
  index: string;
  category: "broad" | "sector" | "factor" | "defensive" | "custom";
  fund: string;
  expense_ratio: number | null;
  risk: string;
  price: number | null;
  ret_1d: number | null;
  ret_1w: number | null;
  ret_1m: number | null;
  ret_3m: number | null;
  ret_6m: number | null;
  ret_1y: number | null;
  vol_20d_pct: number | null;
  max_dd_1y_pct: number | null;
  avg_value_cr: number | null;
  liquidity: "HIGH" | "MEDIUM" | "THIN" | "UNKNOWN";
  rsi: number | null;
  ema20: number | null;
  ema50: number | null;
  sma200: number | null;
  dist_52w_high_pct: number | null;
  signal: "STRONG BUY" | "BUY" | "HOLD" | "SELL" | "STRONG SELL";
  score: number;
  reason: string;
  available: boolean;
}
export interface EtfOverviewResponse {
  etfs: EtfRowDTO[];
  counts: {
    total: number;
    broad: number;
    sector: number;
    factor: number;
    defensive: number;
    strong_buy: number;
    buy: number;
    hold: number;
    sell: number;
    strong_sell: number;
    high_liquidity: number;
  };
  risk_ladder: { tier: string; bucket: string; examples: string; risk: string; note: string }[];
  nifty50_vs_100: { factor: string; shares: string; etf: string }[];
}
export interface EtfCompareResponse {
  a: EtfRowDTO;
  b: EtfRowDTO;
  same_index: boolean;
  liquidity_winner: string | null;
  expense_winner: string | null;
  verdict: string;
}

export const getEtfsOverview = (forceRefresh = false) =>
  fetchAPI<EtfOverviewResponse>(`/api/etfs/overview${forceRefresh ? "?force_refresh=true" : ""}`, {
    timeoutMs: 45000,
  });
export const compareEtfs = (a: string, b: string) =>
  fetchAPI<EtfCompareResponse>(`/api/etfs/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`, {
    timeoutMs: 30000,
  });

// Quant Playbook (/api/quant-playbook) — inspired by Carm1ne6/quant-strategies
export interface QuantPlaybookSignal {
  symbol: string;
  sector: string;
  strategy_key: string;
  strategy_name: string;
  firm: string;
  signal: "STRONG BUY" | "BUY" | "HOLD" | "SELL" | "STRONG SELL";
  confidence: "HIGH" | "MEDIUM" | "LOW";
  score: number;
  price: number;
  stop_loss: number;
  target_1: number;
  ret_5d_pct: number;
  adv_cr: number;
  suggested_qty: number;
  reason: string;
}
export interface QuantPlaybookAttribution {
  unique_symbols: number;
  total_legs: number;
  top_symbols: {
    symbol: string;
    periods: number;
    total_contrib_pct: number;
    avg_ret_pct: number;
    win_rate_pct: number;
  }[];
  top_trades: {
    symbol: string;
    entry_date: string;
    exit_date: string;
    entry_price: number;
    exit_price: number;
    hold_ret_pct: number;
    contrib_pct: number;
  }[];
  worst_trades: {
    symbol: string;
    entry_date: string;
    exit_date: string;
    entry_price: number;
    exit_price: number;
    hold_ret_pct: number;
    contrib_pct: number;
  }[];
  rebalance_log: {
    entry_date: string;
    exit_date: string;
    period_ret_pct: number;
    count: number;
    symbols: string[];
  }[];
}
export interface QuantPlaybookStrategy {
  key: string;
  name: string;
  firm: string;
  citation: string;
  status: "LIVE_CNC" | "SIZING_TOOL" | "RESEARCH" | "SKIPPED";
  rebalance: string;
  description: string;
  portfolio_size: number;
  net_cagr_pct: number;
  sharpe: number;
  sortino: number;
  max_dd_pct: number;
  win_days_pct: number;
  avg_turnover_pct: number;
  cost_drag_ann_pct: number;
  strong_buy_count: number;
  buy_count: number;
  curve: { d: string; v: number }[];
  top_signals: QuantPlaybookSignal[];
  attribution?: QuantPlaybookAttribution;
  weights?: { symbol: string; weight_pct: number; price: number; ann_vol_pct: number }[];
  kelly_meta?: {
    win_rate_pct: number;
    payoff_ratio: number;
    full_kelly_pct: number;
    quarter_kelly_cap_pct: number;
    table?: {
      strategy_key: string;
      strategy_name: string;
      win_rate_pct: number;
      payoff_ratio: number;
      full_kelly_pct: number;
      quarter_kelly_pct: number;
      slot_inr_on_2l: number;
    }[];
  };
  pairs_preview?: {
    pair: string;
    sector: string;
    z_score: number;
    corr: number;
    half_life: number;
    signal: string;
  }[];
  vol_meta?: {
    rv20_pct: number;
    rv60_pct: number;
    regime: string;
    recommended_exposure_pct: number;
  } | null;
}
export interface QuantPlaybookRadarItem {
  id: string;
  name: string;
  replaces: string;
  status: "LIVE" | "PARTIAL" | "UNAVAILABLE" | "SKIPPED";
  signal: "BULLISH" | "BEARISH" | "NEUTRAL";
  headline: string;
  detail: string;
}
export interface QuantPlaybookResponse {
  ok: boolean;
  error?: string;
  universe: string;
  missing_symbols?: string[];
  generated_at: string;
  date_range?: { start: string; end: string };
  benchmark?: { name: string; cagr_pct: number; sharpe: number; max_dd_pct: number; curve: { d: string; v: number }[] };
  summary?: {
    total_strategies: number;
    live_cnc: number;
    research_or_tool: number;
    skipped: number;
    strong_buy_signals: number;
    buy_signals: number;
    universe_symbols: number;
    stale_excluded?: number;
    history_bars: number;
    nifty_cagr_pct: number;
    nifty_sharpe: number;
    nifty_max_dd_pct: number;
  };
  strategies: QuantPlaybookStrategy[];
  signals: QuantPlaybookSignal[];
  radar: QuantPlaybookRadarItem[];
}
export interface QuantPlaybookFilterParams {
  universe?: string;
  custom_symbols?: string;
  min_price?: number | null;
  max_price?: number | null;
  force_refresh?: boolean;
}
export const getQuantPlaybookOverview = (
  universeOrParams?: string | QuantPlaybookFilterParams,
  forceRefresh = false,
) => {
  const params: QuantPlaybookFilterParams =
    typeof universeOrParams === "string"
      ? { universe: universeOrParams, force_refresh: forceRefresh }
      : universeOrParams || {};
  const qs = new URLSearchParams();
  if (params.universe) qs.set("universe", params.universe);
  if (params.custom_symbols && params.custom_symbols.trim()) qs.set("custom_symbols", params.custom_symbols.trim());
  if (params.min_price !== null && params.min_price !== undefined && params.min_price > 0) qs.set("min_price", String(params.min_price));
  if (params.max_price !== null && params.max_price !== undefined && params.max_price > 0) qs.set("max_price", String(params.max_price));
  if (params.force_refresh) qs.set("force_refresh", "true");
  const suffix = qs.toString();
  return fetchAPI<QuantPlaybookResponse>(`/api/quant-playbook/overview${suffix ? `?${suffix}` : ""}`, {
    timeoutMs: 120000,
  });
};

export interface QuantPlaybookTradeRow {
  id: number;
  symbol: string;
  signal_date: string;
  buy_date: string;
  buy_price: number;
  sell_date: string;
  sell_price: number;
  qty: number;
  invested_inr: number;
  exit_value_inr: number;
  cost_inr: number;
  net_pnl_inr: number;
  net_pnl_pct: number;
  status: "CLOSED" | "OPEN";
}
export interface QuantPlaybookTradesResponse {
  ok: boolean;
  error?: string;
  strategy_key: string;
  slot_inr: number;
  execution_model: string;
  date_range?: { start: string; end: string };
  summary: {
    total_trades: number;
    closed_trades: number;
    open_trades: number;
    wins: number;
    losses: number;
    win_rate_pct: number;
    portfolio_size: number;
    peak_capital_inr: number;
    total_profit_inr: number;
    total_loss_inr: number;
    total_cost_inr: number;
    net_pnl_inr: number;
    simple_roi_pct: number;
  };
  trades: QuantPlaybookTradeRow[];
}
export const getQuantPlaybookTrades = (
  strategy: string,
  slotInr = 50000,
  universeOrParams?: string | QuantPlaybookFilterParams,
) => {
  const params: QuantPlaybookFilterParams =
    typeof universeOrParams === "string"
      ? { universe: universeOrParams }
      : universeOrParams || {};
  const qs = new URLSearchParams({ strategy, slot_inr: String(slotInr) });
  if (params.universe) qs.set("universe", params.universe);
  if (params.custom_symbols && params.custom_symbols.trim()) qs.set("custom_symbols", params.custom_symbols.trim());
  if (params.min_price !== null && params.min_price !== undefined && params.min_price > 0) qs.set("min_price", String(params.min_price));
  if (params.max_price !== null && params.max_price !== undefined && params.max_price > 0) qs.set("max_price", String(params.max_price));
  return fetchAPI<QuantPlaybookTradesResponse>(`/api/quant-playbook/trades?${qs.toString()}`, {
    timeoutMs: 120000,
  });
};

export interface StrategyLeaderboardRow {
  rank: number;
  strategy_key: string;
  strategy_name: string;
  total_trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  profit_factor: number;
  total_profit_inr: number;
  total_loss_inr: number;
  total_cost_inr: number;
  net_pnl_inr: number;
  peak_capital_inr: number;
  simple_roi_pct: number;
}
export interface QuantPlaybookAllTradesResponse {
  ok: boolean;
  slot_inr: number;
  total_strategies: number;
  total_combined_trades: number;
  winner: StrategyLeaderboardRow | null;
  leaderboard: StrategyLeaderboardRow[];
  trades: (QuantPlaybookTradeRow & { strategy_key: string; strategy_name: string })[];
}
export const getQuantPlaybookAllTrades = (
  slotInr = 20000,
  params?: QuantPlaybookFilterParams & { include_trades?: boolean },
) => {
  const qs = new URLSearchParams({ slot_inr: String(slotInr) });
  if (params?.universe) qs.set("universe", params.universe);
  if (params?.custom_symbols && params.custom_symbols.trim()) qs.set("custom_symbols", params.custom_symbols.trim());
  if (params?.min_price !== null && params?.min_price !== undefined && params.min_price > 0) qs.set("min_price", String(params.min_price));
  if (params?.max_price !== null && params?.max_price !== undefined && params.max_price > 0) qs.set("max_price", String(params.max_price));
  if (params?.include_trades) qs.set("include_trades", "true");
  return fetchAPI<QuantPlaybookAllTradesResponse>(`/api/quant-playbook/trades-all?${qs.toString()}`, {
    timeoutMs: 120000,
  });
};

export interface ConsensusSignalEntry {
  symbol: string;
  sector: string;
  votes: number;
  voters: string[];
  signal: "STRONG BUY" | "BUY" | "HOLD" | "SELL" | "STRONG SELL";
  weight: number;
  crowded: boolean;
  headline: string;
  price: number;
  stop_loss: number;
  target_1: number;
  ret_5d_pct: number;
  ret_3m_pct: number;
  adv_cr: number;
  above_200dma: boolean;
}
export interface QuantPlaybookConsensusResponse {
  ok: boolean;
  as_of: string;
  universe: string;
  regime: {
    label?: string;
    nifty?: number;
    sma200?: number;
    dist_pct?: number;
    recommended_size?: string;
  };
  counts: {
    strong_buy_3: number;
    strong_buy_4: number;
    buy_2: number;
    crowded_5plus: number;
    sell: number;
    strong_sell: number;
  };
  buckets: {
    pb_votes_3: ConsensusSignalEntry[];
    pb_votes_4: ConsensusSignalEntry[];
    pb_votes_2: ConsensusSignalEntry[];
    crowded: ConsensusSignalEntry[];
    sell: ConsensusSignalEntry[];
    strong_sell: ConsensusSignalEntry[];
  };
}
export const getQuantPlaybookConsensus = (universe?: string, forceRefresh = false) => {
  const qs = new URLSearchParams();
  if (universe) qs.set("universe", universe);
  if (forceRefresh) qs.set("force_refresh", "true");
  const suffix = qs.toString();
  return fetchAPI<QuantPlaybookConsensusResponse>(`/api/quant-playbook/consensus${suffix ? `?${suffix}` : ""}`, {
    timeoutMs: 60000,
  });
};
export const runPlaybookForwardNow = () =>
  fetchAPI<{ ok?: boolean; opened_count?: number; signals_detected?: number; error?: string }>(
    `/api/quant-playbook/run-forward`,
    { method: "POST", body: JSON.stringify({}), timeoutMs: 120000 },
  );

export interface PortfolioBuilderRow {
  symbol: string;
  sector: string;
  verdict: "KEEP" | "WATCH" | "REMOVE";
  reason: string;
  price: number;
  in_price_filter: boolean;
  composite_score: number;
  strategy_votes: number;
  adv_cr: number;
  ret_5d_pct: number;
  ret_3m_pct: number;
  ret_1y_pct: number;
  sharpe_1y: number;
  ann_vol_pct: number;
  max_dd_1y_pct: number;
  dist_52w_pct: number;
  above_200dma: boolean;
  above_50dma: boolean;
  stop_loss: number;
  target_1: number;
  // Allocation-only fields
  target_weight_pct?: number;
  target_budget_inr?: number;
  qty?: number;
  allocated_inr?: number;
  actual_weight_pct?: number;
  risk_at_sl_inr?: number;
  reward_at_t1_inr?: number;
}
export interface QuantPlaybookBuilderResponse {
  ok: boolean;
  error?: string;
  universe: string;
  missing_symbols?: string[];
  as_of: string;
  initial_capital_inr: number;
  max_positions: number;
  weighting: "equal" | "score_weighted";
  price_filter: { min_price: number | null; max_price: number | null };
  summary: {
    total_symbols: number;
    keep_count: number;
    watch_count: number;
    remove_count: number;
    allocated_positions: number;
    total_allocated_inr: number;
    remaining_cash_inr: number;
    deployed_pct: number;
    total_risk_at_sl_inr: number;
    total_risk_pct: number;
  };
  allocation: PortfolioBuilderRow[];
  keep: PortfolioBuilderRow[];
  watch: PortfolioBuilderRow[];
  remove: PortfolioBuilderRow[];
}
export const getQuantPlaybookBuilder = (
  params: QuantPlaybookFilterParams & {
    initial_capital?: number;
    max_positions?: number;
    weighting?: "equal" | "score_weighted";
  },
) => {
  const qs = new URLSearchParams({
    initial_capital: String(params.initial_capital ?? 200000),
    max_positions: String(params.max_positions ?? 10),
    weighting: params.weighting ?? "equal",
  });
  if (params.universe) qs.set("universe", params.universe);
  if (params.custom_symbols && params.custom_symbols.trim()) qs.set("custom_symbols", params.custom_symbols.trim());
  if (params.min_price !== null && params.min_price !== undefined && params.min_price > 0) qs.set("min_price", String(params.min_price));
  if (params.max_price !== null && params.max_price !== undefined && params.max_price > 0) qs.set("max_price", String(params.max_price));
  return fetchAPI<QuantPlaybookBuilderResponse>(`/api/quant-playbook/portfolio-builder?${qs.toString()}`, {
    timeoutMs: 120000,
  });
};

// Quant Desk 24/7 (/api/quant-desk) — inspired by Carm1ne6/quant-desk-24-7
export interface QuantDeskResult {
  key: string;
  name: string;
  group: string;
  is_control: boolean;
  trades: number;
  sharpe_is: number;
  sharpe_oos: number;
  sharpe_15x: number;
  sharpe_2x: number;
  max_dd_pct: number;
  walk_forward_pct: number;
  dsr: number;
  checks: Record<string, boolean>;
  gate_status: "SURVIVES" | "DIES";
  critic_verdict: "AGREE" | "DISAGREE";
  critic_note: string;
  final_status: "SURVIVES" | "DIES" | "CAUGHT";
  fail_reason: string;
  oos_spark: number[];
}
export interface QuantDeskSignal {
  symbol: string;
  sector: string;
  strategy_key: string;
  strategy_name: string;
  source_status: string;
  signal: "STRONG BUY" | "BUY" | "HOLD" | "SELL" | "STRONG SELL";
  confidence: "HIGH" | "MEDIUM" | "LOW";
  price: number;
  stop_loss: number;
  target_1: number;
  adv_cr: number;
  suggested_qty: number;
  reason: string;
}
export interface QuantDeskResponse {
  ok: boolean;
  error?: string;
  universe: string;
  generated_at: string;
  date_range?: { is_start: string; is_end: string; oos_start: string; oos_end: string };
  summary?: {
    tested: number;
    survivors: number;
    killed: number;
    skipped: number;
    controls_caught: number;
    controls_total: number;
    universe_symbols: number;
    regime: string;
    strong_buy_signals: number;
    buy_signals: number;
    is_fallback_picks: boolean;
  };
  funnel: { id: string; label: string; count: number; total: number; pct: number }[];
  results: QuantDeskResult[];
  controls: QuantDeskResult[];
  skipped: { key: string; name: string; reason: string }[];
  signals: QuantDeskSignal[];
  memo: string[];
}
export const getQuantDeskOverview = (universe?: string, forceRefresh = false) => {
  const qs = new URLSearchParams();
  if (universe) qs.set("universe", universe);
  if (forceRefresh) qs.set("force_refresh", "true");
  const suffix = qs.toString();
  return fetchAPI<QuantDeskResponse>(`/api/quant-desk/overview${suffix ? `?${suffix}` : ""}`, {
    timeoutMs: 90000,
  });
};


