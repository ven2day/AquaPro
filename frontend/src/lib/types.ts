export interface Quote {
  ticker: string;
  name: string;
  price: number;
  change: number;
  change_percent: number;
  volume: number;
  high: number;
  low: number;
  open: number;
  prev_close: number;
  market_cap?: number;
  pe_ratio?: number;
  fifty_two_week_high?: number;
  fifty_two_week_low?: number;
}

export interface ChartDataPoint {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface MarketStatus {
  session: string;
  is_trading_day: boolean;
  expected_trading_date?: string;
  data_refreshed_at?: string | null;
  data_refreshed_at_ist?: string | null;
  nifty: {
    price: number;
    change: number;
    change_percent: number;
    latest_bar?: string | null;
    fetched_at?: string | null;
    fetched_at_ist?: string | null;
    source?: string | null;
  };
  banknifty: {
    price: number;
    change: number;
    change_percent: number;
    latest_bar?: string | null;
    fetched_at?: string | null;
    fetched_at_ist?: string | null;
    source?: string | null;
  };
}

export interface WatchlistSRZone {
  level: number;
  zone_low: number;
  zone_high: number;
  distance_pct: number;
  strength?: number;
  score?: number;
  confluence?: string[];
  role_flipped?: boolean;
}

export interface WatchlistSeasonality {
  month: number;
  month_name: string;
  short_name: string;
  avg_return_pct: number;
  win_rate: number;
  sample_years: number;
  current_year_return_pct?: number | null;
  signal: "BULLISH" | "BEARISH" | "NEUTRAL" | string;
}

export interface WatchlistOrderBlock {
  side: "BULL" | "BEAR";
  bull: boolean;
  bot: number;
  top: number;
  mid: number;
  status: string;
  quality: number;
  dist_pct?: number | null;
  ob_sl?: number | null;
  date_str?: string | null;
}

export interface WatchlistEntryTiming {
  verdict: "BUY_NOW" | "WAIT_PULLBACK" | "AVOID_BEARISH" | "NEUTRAL" | string;
  label: string;
  can_buy_now: boolean;
  flow_side: string;
  flow_agree: number;
  entry_price: number;
  stop_loss: number;
  target_1: number;
  target_2: number;
  rr_ratio: number;
  reasons: string[];
}

export interface WatchlistItem {
  ticker: string;
  symbol: string;
  exchange: string;
  name: string;
  price: number | null;
  change: number | null;
  change_percent: number | null;
  added_at: string;
  latest_bar?: string | null;
  fetched_at?: string | null;
  fetched_at_ist?: string | null;
  source?: string | null;
  support?: WatchlistSRZone | null;
  resistance?: WatchlistSRZone | null;
  seasonality?: WatchlistSeasonality | null;
  order_block?: WatchlistOrderBlock | null;
  entry_timing?: WatchlistEntryTiming | null;
}

export interface AnalysisRequest {
  ticker: string;
  trade_date: string;
  analysts: string[];
  max_debate_rounds: number;
  max_risk_discuss_rounds: number;
}

export interface AnalysisResult {
  task_id: string;
  ticker: string;
  trade_date: string;
  signal: string;
  market_report?: string;
  sentiment_report?: string;
  news_report?: string;
  fundamentals_report?: string;
  investment_plan?: string;
  trader_investment_plan?: string;
  final_trade_decision?: string;
  bull_history?: string;
  bear_history?: string;
  risk_aggressive_history?: string;
  risk_conservative_history?: string;
  risk_neutral_history?: string;
  stats?: Record<string, number>;
  duration_seconds?: number;
  created_at?: string;
}

export interface AnalysisHistoryItem {
  task_id: string;
  ticker: string;
  trade_date: string;
  signal: string;
  duration_seconds: number;
  entry_price?: number;
  exit_price?: number;
  pnl_pct?: number;
  pnl_status?: string;
  created_at: string;
}

/** Token and cost totals from StatsCallback.summary() (backend/stats_callback.py). */
export interface AnalysisStatsSummary {
  llm_calls: number;
  tool_calls: number;
  tokens_in: number;
  tokens_out: number;
  total_tokens: number;
  cost_usd: number;
  cost_inr: number;
  per_model: Record<string, { input: number; output: number }>;
}

/** Events on the analysis WebSocket (routers/analysis._run_analysis_sync). */
export interface WSEvent {
  type: "report" | "debate" | "risk_debate" | "signal" | "agent_status" | "complete" | "error" | "stats" | "heartbeat";
  section?: string;
  content?: string;
  side?: string;
  agent?: string;
  status?: string;
  decision?: string;
  ticker?: string;
  message?: string;
  duration_seconds?: number;
  llm_calls?: number;
  tool_calls?: number;
  tokens_in?: number;
  tokens_out?: number;
  // "heartbeat" events
  chunk?: number;
  last_activity?: string;
  // "stats" events spread the whole stats summary; "complete" nests it under `stats`
  total_tokens?: number;
  cost_usd?: number;
  cost_inr?: number;
  per_model?: AnalysisStatsSummary["per_model"];
  stats?: AnalysisStatsSummary;
}

export type Signal = "STRONG BUY" | "BUY" | "HOLD" | "SELL" | "STRONG SELL" | "SHORT" | "OVERWEIGHT" | "UNDERWEIGHT";
