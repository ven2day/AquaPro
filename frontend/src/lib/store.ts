"use client";

import { create } from "zustand";
import { persist, createJSONStorage } from "zustand/middleware";
import {
  runAnalysis,
  connectAnalysisWS,
  getScannerUniverses,
  upsertCustomUniverse,
  deleteCustomUniverse,
} from "@/lib/api";
import type { WSEvent } from "@/lib/types";

export interface RecommendationSignal {
  type: string;
  direction: "BULLISH" | "BEARISH" | "FADE" | "NEUTRAL";
  value: string;
  weight: number;
}

export type RecommendationInterval = "1d" | "2h" | "4h";

export type CanonicalStrategyKey =
  | "breakout"
  | "volume"
  | "sr_bounce"
  | "gap"
  | "trend"
  | "seasonal"
  | "dhan_catalyst"
  | "cas_auction";

export interface OrderBlockZone {
  side: "BULL" | "BEAR";
  bull: boolean;
  bot: number;
  top: number;
  mid: number;
  status: "IN_ZONE" | "UNTESTED" | "RETESTED_HELD" | "MITIGATED";
  quality: number;
  quality_notes?: string[];
  dist_pct?: number | null;
  age_bars?: number;
  ob_sl?: number;
  date_str?: string | null;
  str?: number;
}

export interface FlowCheck {
  key: "vwap" | "poc" | "buy_pct" | "cvd" | "imb" | string;
  label: string;
  dir: number;
}

export interface FlowConfluence {
  side: "BULL" | "BEAR" | "FLAT";
  agree: number;
  total_checks: number;
  bull: number;
  bear: number;
  neutral: number;
  score: number;
  label: string;
  vwap?: number | null;
  poc?: number | null;
  buy_pct?: number | null;
  cvd?: number | null;
  book_imbalance_pct?: number | null;
  rupee_flow_cr?: number | null;
  strength_score?: number | null;
  checks?: FlowCheck[];
}

export interface DhanIntelItem {
  news_sentiment?: "POSITIVE" | "NEGATIVE" | "NEUTRAL" | null;
  latest_headline?: string | null;
  mover_tags?: string[];
  tech_consensus?: "BULLISH" | "BEARISH" | "NEUTRAL" | null;
  tech_bullish_count?: number | null;
  tech_bearish_count?: number | null;
  tech_total_votes?: number | null;
  adx_14?: number | null;
  pivot_s1?: number | null;
  pivot_r1?: number | null;
  pivot_r2?: number | null;
  roe?: number | null;
  pe_ratio?: number | null;
  debt_to_equity?: number | null;
  institutional_holding_pct?: number | null;
  fundamental_quality?: "STRONG" | "WEAK" | "NEUTRAL" | null;
  cas_active?: boolean;
  cas_iep?: number | null;
  cas_reference_price?: number | null;
  cas_iep_vs_ref_pct?: number | null;
  cas_buy_sell_ratio?: number | null;
  cas_imbalance_qty?: number | null;
  btst_signal?: "BULLISH_BTST" | "BEARISH_CLOSE" | null;
  flow_label?: string | null;
  flow_side?: "BULL" | "BEAR" | "FLAT" | null;
  flow_agree?: number | null;
  flow_total?: number | null;
  flow_strength?: number | null;
  book_imbalance_pct?: number | null;
  vwap?: number | null;
  poc?: number | null;
  predicted_next_open?: number | null;
  predicted_price_range?: [number, number] | null;
  prediction_basis?: string | null;
}

export interface DhanIntelligenceSummary {
  enabled: boolean;
  enriched_count: number;
  movers_matched?: number;
  news_catalysts?: number;
  tech_24_evaluated?: number;
  company_fundamentals_evaluated?: number;
  cas_live_matched?: number;
  quote_depth_matched?: number;
  cas_window_active?: boolean;
}

export interface TripleBarrierPlan {
  prob_target_first?: number;
  target_price?: number;
  stop_price?: number;
  target_pct?: number;
  stop_pct?: number;
  atr_14?: number;
  expected_r?: number;
  horizon_days?: number;
}

export interface SwingForecastCompact {
  model_version?: "lgbm_v2" | "logistic_v1" | string;
  conviction_tier?: "HIGH CONVICTION UP" | "MODERATE UP" | "NO EDGE / SKIP" | "MODERATE DOWN" | "HIGH CONVICTION DOWN" | string;
  forecast_bias?: "STRONG UP" | "UP" | "NEUTRAL" | "DOWN" | "STRONG DOWN";
  is_pre_move?: boolean;
  advance_signal?: string;
  early_drivers?: string[];
  early_warnings?: string[];
  prob_up_5d?: number;
  prob_up_10d?: number;
  prob_up_20d?: number;
  expected_10d_median_pct?: number;
  expected_10d_range?: [number, number];
  triple_barrier?: TripleBarrierPlan;
  wf_accuracy_10d_pct?: number | null;
  oos_top10_win_pct?: number | null;
  hmm_state?: "ACCUMULATION" | "MARKUP" | "DISTRIBUTION" | "MARKDOWN" | string;
  hmm_confidence_pct?: number;
  deliv_pct?: number | null;
  deliv_zscore?: number | null;
  accumulation_tag?: string | null;
  mansfield_rs_pct?: number | null;
  rs_rating?: string | null;
  squeeze_on?: boolean;
  squeeze_fired?: boolean;
  momentum_dir?: string;
  vcp_score?: number;
  divergence_bias?: string;
  smc_bias?: string;
  latest_bos_choch?: string | null;
}

export interface RecommendationItem {
  ticker: string;
  symbol: string;
  interval?: RecommendationInterval;
  bar_status?: "FORMING" | "CLOSED";
  price: number;
  change_pct: number;
  rsi: number | null;
  score: number;
  direction: "STRONG BUY" | "BUY" | "NEUTRAL" | "SELL" | "STRONG SELL";
  confidence: "HIGH" | "MEDIUM" | "LOW";
  success_probability: number;
  signals: RecommendationSignal[];
  strategy_tags?: CanonicalStrategyKey[];
  plain_summary?: string;
  in_nifty50?: boolean;
  in_nifty100?: boolean;
  in_619_csv?: boolean;
  in_custom_csv?: boolean;
  csv_lists?: string[];
  bullish_signal_count: number;
  bearish_signal_count: number;
  near_support: number;
  near_resistance: number;
  market_bias_applied?: string;
  sector?: string;
  concentration_warning?: string | null;
  concentration_breach?: boolean;
  event_warning?: string;
  upcoming_events?: unknown[];
  horizon?: "SHORT_TERM" | "LONG_TERM" | "BOTH";
  short_term_score?: number;
  long_term_score?: number;
  setup_type?: string;
  trade_plan?: {
    entry_limit: number;
    entry_zone_low?: number;
    entry_zone_high?: number;
    stop_loss: number;
    ob_stop_loss?: number | null;
    target_1: number;
    target_2?: number;
    atr_14: number;
    rr_ratio: number;
  };
  order_block?: OrderBlockZone | null;
  order_block_zones?: OrderBlockZone[];
  flow_confluence?: FlowConfluence | null;
  data_fetched_at?: string;
  data_fetched_at_ist?: string;
  latest_bar_date?: string;
  data_source?: string;
  cache_hit?: boolean;
  is_stale_bar?: boolean;
  dhan_intel?: DhanIntelItem;
  swing_forecast?: SwingForecastCompact | null;
}

export interface DataFreshnessSummary {
  refreshed_at: string;
  refreshed_at_ist: string;
  expected_trading_date: string;
  market_open?: boolean;
  live_mode?: boolean;
  force_refresh?: boolean;
  interval?: RecommendationInterval;
  include_forming?: boolean;
  total_symbols: number;
  analyzed_ok: number;
  failed_count: number;
  failed_symbols?: string[];
  stale_count: number;
  stale_symbols?: string[];
  live_fetches?: number;
  cache_hits?: number;
  oldest_bar_date?: string | null;
  newest_bar_date?: string | null;
  oldest_fetched_at?: string | null;
  newest_fetched_at?: string | null;
  newest_fetched_at_ist?: string | null;
  sources?: Record<string, number>;
}

export interface UniverseBreakdown {
  total_symbols: number;
  nifty50_symbols?: number;
  nifty100_symbols: number;
  custom_csv_symbols: number;
  custom_lists_count: number;
}

export interface RecommendationsPayload {
  universe: string;
  interval?: RecommendationInterval;
  include_forming?: boolean;
  total_analyzed: number;
  total_with_signals: number;
  universe_breakdown?: UniverseBreakdown;
  market_bias: unknown;
  today_market_events: unknown[];
  concentration_summary: unknown;
  active_regime: string | null;
  regime_weight_overrides_active: number;
  dhan_intelligence?: DhanIntelligenceSummary;
  data_freshness?: DataFreshnessSummary;
  strong_buys: RecommendationItem[];
  buys: RecommendationItem[];
  sells: RecommendationItem[];
  strong_sells: RecommendationItem[];
  short_term_buys?: RecommendationItem[];
  long_term_buys?: RecommendationItem[];
  csv_stocks?: RecommendationItem[];
}

interface RecommendationWorkflowState {
  data: RecommendationsPayload | null;
  picks: RecommendationItem[];
  universe: string;
  minSignals: number;
  interval: RecommendationInterval;
  includeForming: boolean;
  liveMode: boolean;
  liveRefreshSeconds: number;
  selectedTicker: string;
  source: "recommendations" | "dashboard" | null;
  updatedAt: string | null;

  setRecommendations: (
    data: RecommendationsPayload,
    opts?: {
      universe?: string;
      minSignals?: number;
      interval?: RecommendationInterval;
      includeForming?: boolean;
      source?: "recommendations" | "dashboard";
      force?: boolean;
    },
  ) => void;
  setUniverse: (universe: string) => void;
  setMinSignals: (minSignals: number) => void;
  setInterval: (interval: RecommendationInterval) => void;
  setIncludeForming: (includeForming: boolean) => void;
  setLiveMode: (liveMode: boolean) => void;
  setLiveRefreshSeconds: (seconds: number) => void;
  setSelectedTicker: (ticker: string) => void;
  clearRecommendations: () => void;
}

function flattenRankedPicks(data: RecommendationsPayload): RecommendationItem[] {
  return [
    ...(data.strong_buys || []),
    ...(data.buys || []),
    ...(data.strong_sells || []),
    ...(data.sells || []),
  ];
}

export const useRecommendationWorkflowStore = create<RecommendationWorkflowState>()(
  persist(
    (set, get) => ({
      data: null,
      picks: [],
      universe: "nifty100_plus_csv",
      minSignals: 2,
      interval: "1d",
      includeForming: true,
      liveMode: true,
      liveRefreshSeconds: 60,
      selectedTicker: "",
      source: null,
      updatedAt: null,

      setRecommendations: (data, opts = {}) => {
        const cur = get();
        // Dashboard TodayPicks should not overwrite an explicit Recommendations scan unless forced.
        if (opts.source === "dashboard" && cur.source === "recommendations" && cur.picks.length > 0 && !opts.force) {
          return;
        }
        const picks = flattenRankedPicks(data);
        set({
          data,
          picks,
          universe: opts.universe ?? data.universe ?? cur.universe,
          minSignals: opts.minSignals ?? cur.minSignals,
          interval: opts.interval ?? data.interval ?? cur.interval,
          includeForming: opts.includeForming ?? data.include_forming ?? cur.includeForming,
          selectedTicker: picks[0]?.ticker || "",
          source: opts.source ?? "recommendations",
          updatedAt: new Date().toISOString(),
        });
      },

      setUniverse: (universe) => set({ universe }),
      setMinSignals: (minSignals) => set({ minSignals }),
      setInterval: (interval) => set({ interval }),
      setIncludeForming: (includeForming) => set({ includeForming }),
      setLiveMode: (liveMode) => set({ liveMode }),
      setLiveRefreshSeconds: (liveRefreshSeconds) => set({ liveRefreshSeconds }),
      setSelectedTicker: (ticker) => set({ selectedTicker: ticker }),
      clearRecommendations: () =>
        set({ data: null, picks: [], selectedTicker: "", source: null, updatedAt: null }),
    }),
    {
      name: "aquapro-recommendation-workflow-v2",
      storage: createJSONStorage(() => localStorage),
      onRehydrateStorage: () => (state) => {
        if (state && state.universe === "all_csv_sectors") {
          state.universe = "nifty100_plus_csv";
        }
      },
    },
  ),
);

interface AnalysisOptions {
  analysts?: string[];
  max_debate_rounds?: number;
  max_risk_discuss_rounds?: number;
  output_language?: string;
}

interface AnalysisStats {
  llm_calls: number;
  tool_calls: number;
  tokens_in: number;
  tokens_out: number;
  total_tokens: number;
  cost_usd: number;
  cost_inr: number;
  per_model?: Record<string, { input: number; output: number }>;
}

// POST /api/analysis/run → backend/models.AnalysisResponse
type AnalysisStartResponse = { task_id: string; status: string; ticker: string; trade_date: string };

interface AnalysisState {
  taskId: string | null;
  ticker: string;
  tradeDate: string;
  status: "idle" | "running" | "completed" | "error";
  reports: Record<string, string>;
  debates: { bull: string; bear: string };
  riskDebates: { aggressive: string; conservative: string; neutral: string };
  signal: string | null;
  error: string | null;
  duration: number | null;
  ws: WebSocket | null;
  heartbeat: string;
  lastUpdateAt: number;
  stats: AnalysisStats | null;

  start: (ticker: string, tradeDate: string, options?: AnalysisOptions) => Promise<void>;
  reset: () => void;
}

export const useAnalysisStore = create<AnalysisState>((set, get) => ({
  taskId: null,
  ticker: "",
  tradeDate: "",
  status: "idle",
  reports: {},
  debates: { bull: "", bear: "" },
  riskDebates: { aggressive: "", conservative: "", neutral: "" },
  signal: null,
  error: null,
  duration: null,
  ws: null,
  heartbeat: "",
  lastUpdateAt: 0,
  stats: null,

  start: async (ticker: string, tradeDate: string, options: AnalysisOptions = {}) => {
    // Close existing WS if any
    const existingWs = get().ws;
    if (existingWs) {
      try { existingWs.close(); } catch {}
    }

    set({
      taskId: null,
      ticker,
      tradeDate,
      status: "running",
      reports: {},
      debates: { bull: "", bear: "" },
      riskDebates: { aggressive: "", conservative: "", neutral: "" },
      signal: null,
      error: null,
      duration: null,
      ws: null,
      heartbeat: "Initializing pipeline...",
      lastUpdateAt: Date.now(),
      stats: null,
    });

    try {
      const result = (await runAnalysis({
        ticker,
        trade_date: tradeDate,
        analysts: options.analysts,
        max_debate_rounds: options.max_debate_rounds,
        max_risk_discuss_rounds: options.max_risk_discuss_rounds,
        output_language: options.output_language,
      })) as AnalysisStartResponse;
      const taskId = result.task_id;

      const ws = connectAnalysisWS(taskId, (event: WSEvent) => {
        const state = get();
        switch (event.type) {
          case "heartbeat":
            set({ heartbeat: event.last_activity || `Processing chunk #${event.chunk}`, lastUpdateAt: Date.now() });
            break;
          case "report":
            set({ reports: { ...state.reports, [event.section!]: event.content! }, lastUpdateAt: Date.now() });
            break;
          case "debate":
            set({ debates: { ...state.debates, [event.side!]: event.content! }, lastUpdateAt: Date.now() });
            break;
          case "risk_debate":
            set({ riskDebates: { ...state.riskDebates, [event.side!]: event.content! }, lastUpdateAt: Date.now() });
            break;
          case "signal":
            set({ signal: event.decision!, lastUpdateAt: Date.now() });
            break;
          case "stats":
            set({
              stats: {
                llm_calls: event.llm_calls || 0,
                tool_calls: event.tool_calls || 0,
                tokens_in: event.tokens_in || 0,
                tokens_out: event.tokens_out || 0,
                total_tokens: event.total_tokens || 0,
                cost_usd: event.cost_usd || 0,
                cost_inr: event.cost_inr || 0,
                per_model: event.per_model,
              },
              lastUpdateAt: Date.now(),
            });
            break;
          case "complete":
            ws.close();
            set({
              status: "completed",
              duration: event.duration_seconds ?? null,
              ws: null,
              heartbeat: "Complete",
              stats: event.stats
                ? {
                    llm_calls: event.stats.llm_calls || 0,
                    tool_calls: event.stats.tool_calls || 0,
                    tokens_in: event.stats.tokens_in || 0,
                    tokens_out: event.stats.tokens_out || 0,
                    total_tokens: event.stats.total_tokens || 0,
                    cost_usd: event.stats.cost_usd || 0,
                    cost_inr: event.stats.cost_inr || 0,
                    per_model: event.stats.per_model,
                  }
                : get().stats,
            });
            break;
          case "error":
            ws.close();
            set({ status: "error", error: event.message ?? "Unknown error", ws: null });
            break;
        }
      });

      set({ taskId, ws });
    } catch (e) {
      set({ status: "error", error: (e as Error).message });
    }
  },

  reset: () => {
    const ws = get().ws;
    if (ws) {
      try { ws.close(); } catch {}
    }
    set({
      taskId: null,
      ticker: "",
      tradeDate: "",
      status: "idle",
      reports: {},
      debates: { bull: "", bear: "" },
      riskDebates: { aggressive: "", conservative: "", neutral: "" },
      signal: null,
      error: null,
      duration: null,
      ws: null,
      heartbeat: "",
      lastUpdateAt: 0,
      stats: null,
    });
  },
}));

export interface UniverseOption {
  slug: string;
  label: string;
  count: number;
  sample?: string[];
  symbols?: string[];
  is_custom: boolean;
  is_combined?: boolean;
  is_master?: boolean;
  is_sector?: boolean;
  sector_name?: string | null;
  short_name?: string | null;
  nifty50_count?: number;
  nifty100_count?: number;
  sectors_619_count?: number;
  csv_total_symbols?: number;
  csv_unique_added?: number;
  custom_lists_count?: number;
}

const DEFAULT_UNIVERSES: UniverseOption[] = [
  { slug: "nifty100_plus_csv", label: "NIFTY 100 + My CSV", count: 100, is_custom: false, is_combined: true },
  { slug: "unified", label: "Unified (All Equities)", count: 625, is_custom: false, is_master: true },
  { slug: "nifty100", label: "NIFTY 100", count: 100, is_custom: false },
  { slug: "nifty50", label: "NIFTY 50", count: 50, is_custom: false },
];

interface UniverseStoreState {
  items: UniverseOption[];
  loaded: boolean;
  fetchUniverses: (force?: boolean) => Promise<void>;
  saveCsvUniverse: (name: string, csvText: string, slug?: string) => Promise<UniverseOption>;
  removeCustomUniverse: (slug: string) => Promise<void>;
}

export const useUniverseStore = create<UniverseStoreState>((set, get) => ({
  items: DEFAULT_UNIVERSES,
  loaded: false,
  fetchUniverses: async (force = false) => {
    if (get().loaded && !force) return;
    try {
      const res = (await getScannerUniverses()) as { items?: UniverseOption[] };
      if (Array.isArray(res?.items) && res.items.length > 0) {
        const validSlugs = new Set(res.items.map((u) => u.slug));
        const customCount = res.items.filter((u) => u.is_custom).length;
        const wf = useRecommendationWorkflowStore.getState();
        const fallback = validSlugs.has("nifty100_plus_csv")
          ? "nifty100_plus_csv"
          : (res.items[0]?.slug || "nifty100");
        if (!wf.universe || !validSlugs.has(wf.universe)) {
          wf.setUniverse(fallback);
        }
        if (
          wf.data &&
          ((wf.data.universe && !validSlugs.has(wf.data.universe)) ||
            (customCount === 0 && (wf.data.universe_breakdown?.custom_lists_count ?? 0) > 0))
        ) {
          wf.clearRecommendations();
        }
        set({ items: res.items, loaded: true });
      }
    } catch {
      // keep defaults cleanly
    }
  },
  saveCsvUniverse: async (name: string, csvText: string, slug?: string) => {
    const res = (await upsertCustomUniverse({ name, csv_text: csvText, slug })) as UniverseOption;
    await get().fetchUniverses(true);
    return res;
  },
  removeCustomUniverse: async (slug: string) => {
    await deleteCustomUniverse(slug);
    const norm = slug.trim().toLowerCase();
    const wf = useRecommendationWorkflowStore.getState();
    if ((wf.universe || "").trim().toLowerCase() === norm) {
      wf.setUniverse("nifty100_plus_csv");
    }
    if (
      wf.data &&
      ((wf.data.universe || "").trim().toLowerCase() === norm ||
        wf.data.universe === "nifty100_plus_csv")
    ) {
      wf.clearRecommendations();
    }
    await get().fetchUniverses(true);
  },
}));
