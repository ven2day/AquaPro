import type { WatchlistItem, MarketStatus } from "@/lib/types";

export interface TerminalTradePlan {
  entry_limit?: number | null;
  entry_zone_low?: number | null;
  entry_zone_high?: number | null;
  stop_loss?: number | null;
  ob_stop_loss?: number | null;
  target_1?: number | null;
  target_2?: number | null;
  atr_14?: number | null;
  rr_ratio?: number | null;
}

export interface TerminalOrderBlock {
  bull?: boolean;
  side?: string;
  bot?: number;
  top?: number;
  status?: string;
  quality?: number;
  ob_sl?: number | null;
  dist_pct?: number | null;
}

export interface TerminalFlowConfluence {
  side?: string;
  agree?: number;
  total_checks?: number;
  label?: string;
  vwap?: number | null;
  poc?: number | null;
  buy_pct?: number | null;
  strength_score?: number | null;
}

export interface TerminalSwingForecast {
  conviction_tier?: string | null;
  forecast_bias?: string | null;
  prob_up_5d?: number | null;
  prob_up_10d?: number | null;
  prob_up_20d?: number | null;
  expected_10d_median_pct?: number | null;
  expected_10d_range?: [number, number] | null;
  hmm_state?: string | null;
  hmm_confidence_pct?: number | null;
  mansfield_rs_pct?: number | null;
  rs_rating?: string | null;
  latest_bos_choch?: string | null;
  deliv_pct?: number | null;
  deliv_zscore?: number | null;
}

export interface TerminalEntryExtension {
  is_extended?: boolean;
  hard_veto?: boolean;
  score?: number;
  reasons?: string[];
  pullback_limit?: number | null;
}

export interface TerminalEntryTurnaround {
  confirmed?: boolean;
  confirm_count?: number;
  triggers?: string[];
  trigger_details?: string[];
  bullish_divergence?: boolean;
  entry_setup?: string;
}

export interface TerminalBreakdownRisk {
  score?: number;
  grade?: "LOW" | "WATCH" | "FALLING_KNIFE" | string;
  reasons?: string[];
}

export interface TerminalPick {
  ticker: string;
  symbol?: string;
  price: number;
  change_pct?: number | null;
  score: number;
  direction: string;
  confidence?: string;
  success_probability?: number | null;
  rsi?: number | null;
  sector?: string | null;
  horizon?: string | null;
  setup_type?: string | null;
  entry_timing?: "BOTTOM_CONFIRMED" | "PULLBACK_BUY" | "WATCH_FLOOR" | "WAIT_PULLBACK" | "FALLING_KNIFE" | "NEUTRAL" | string;
  extension?: TerminalEntryExtension | null;
  turnaround?: TerminalEntryTurnaround | null;
  breakdown_risk?: TerminalBreakdownRisk | null;
  near_support?: number | null;
  near_resistance?: number | null;
  signals?: Array<{ type: string; direction: string; value?: string; weight: number }>;
  strategy_tags?: string[];
  trade_plan?: TerminalTradePlan | null;
  order_block?: TerminalOrderBlock | null;
  flow_confluence?: TerminalFlowConfluence | null;
  swing_forecast?: TerminalSwingForecast | null;
  playbook_consensus?: {
    votes?: number;
    voters?: string[];
    signal?: "STRONG BUY" | "BUY" | "HOLD" | "SELL" | "STRONG SELL";
    weight?: number;
    crowded?: boolean;
    headline?: string;
  } | null;
  in_nifty100?: boolean;
  in_custom_csv?: boolean;
}

export interface TerminalRecommendations {
  universe?: string;
  data_freshness?: {
    total_symbols?: number;
    analyzed_ok?: number;
    stale_count?: number;
    market_open?: boolean;
    newest_bar_date?: string | null;
    newest_fetched_at_ist?: string | null;
  };
  strong_buys: TerminalPick[];
  buys: TerminalPick[];
  wait_pullback?: TerminalPick[];
  avoid_knife?: TerminalPick[];
  sells: TerminalPick[];
  strong_sells: TerminalPick[];
  entry_gate_summary?: {
    passed_buys?: number;
    confirmed_bottoms?: number;
    pullback_buys?: number;
    blocked_extended?: number;
    blocked_falling_knife?: number;
  };
}

export interface TerminalBottomItem {
  ticker: string;
  name?: string;
  sector?: string;
  price: number;
  chg_pct: number;
  bottom_score: number;
  buy_score?: number;
  is_confirmed_bottom?: boolean;
  is_pullback_buy?: boolean;
  entry_timing?: string;
  turnaround?: TerminalEntryTurnaround | null;
  breakdown_risk?: TerminalBreakdownRisk | null;
  extension?: TerminalEntryExtension | null;
  bottom_support: number | null;
  dist_bottom_pct: number | null;
  range_pos_1y_pct: number;
  support_s1?: number | null;
  resistance_r1?: number | null;
  trade_plan?: {
    stop_loss?: number | null;
    target_1?: number | null;
    target_2?: number | null;
    rr_ratio?: number | null;
  };
  metrics?: {
    rsi14?: number | null;
  };
}

export interface TerminalVerdict {
  verdict: "GREEN" | "YELLOW" | "RED";
  label: string;
  action: string;
  universe?: string;
  caution_flags: string[];
  favorable_flags: string[];
  recommended_position_size_pct: number;
  max_trades_today: number;
  min_conviction_required: string;
  reasoning?: string;
  computed_at?: string;
}

export interface TerminalRegime {
  date?: string;
  regime: "BULL" | "BEAR" | "SIDEWAYS" | "HIGH_VOL" | "UNKNOWN";
  reasoning?: string;
  nifty_close?: number;
  sma_50?: number;
  sma_200?: number;
  annualized_vol_pct?: number;
  vol_baseline_pct?: number;
}

export interface TerminalFiiDii {
  bias: "BULLISH" | "BEARISH" | "MIXED" | "NEUTRAL";
  confidence?: string;
  today_fii_net: number | null;
  today_dii_net: number | null;
  fii_5d_net?: number | null;
  dii_5d_net?: number | null;
  data_date?: string;
  reasoning?: string;
}

export interface TerminalConcentration {
  risk_level: "HIGH" | "MEDIUM" | "LOW" | "NONE";
  risk_reason: string;
  total_positions: number;
  total_allocated_pct: number;
  top_sector?: { name: string; count: number; percent: number } | null;
  concentrated_sectors: string[];
  by_sector: Record<
    string,
    {
      count: number;
      percent: number;
      value: number;
      positions: Array<{ ticker: string; source: string; position_value: number }>;
    }
  >;
  limits?: { max_positions_per_sector: number; max_percent_per_sector: number };
}

export interface TerminalPosition {
  tradingsymbol: string;
  exchange: string;
  quantity: number;
  average_price: number;
  last_price: number;
  invested_value: number;
  current_value: number;
  pnl: number;
  pnl_pct: number;
  day_change_pct?: number;
  allocation_pct?: number;
  source: string;
}

export interface TerminalPositionsPayload {
  positions: TerminalPosition[];
  summary?: {
    total_positions: number;
    total_invested: number;
    total_current: number;
    total_pnl: number;
    total_pnl_pct: number;
    total_day_pnl?: number;
    day_pnl_pct?: number;
    dhan_count?: number;
    kite_count?: number;
  };
}

export interface TerminalSectorRow {
  slug: string;
  name: string;
  short_name: string;
  stocks_count: number;
  potential_score: number;
  horizon: "TODAY" | "TOMORROW" | "FEW_DAYS" | "COOLING" | "AVOID";
  horizon_label: string;
  quadrant: "LEADING" | "IMPROVING" | "WEAKENING" | "LAGGING";
  rs_ratio: number;
  rs_momentum: number;
  rs_ratio_delta_5d?: number;
  rs_momentum_delta_5d?: number;
  ret_1d_pct: number;
  ret_5d_pct: number;
  ret_20d_pct: number;
  adv_pct: number;
  pct_above_20dma: number;
  pct_above_50dma: number;
  avg_deliv_zscore?: number | null;
  top_up_stocks?: Array<{ symbol: string; up_score?: number; day_change_pct?: number; ret_5d_pct?: number }>;
  top_down_stocks?: Array<{ symbol: string; down_score?: number; day_change_pct?: number }>;
}

export interface TerminalSectorRadar {
  generated_at_ist?: string;
  benchmark?: string;
  nifty_ret_20d?: number;
  sectors_count?: number;
  sectors: TerminalSectorRow[];
}

export interface TerminalCalendarPayload {
  market_events?: Array<{ date: string; type: string; name: string; impact: string }>;
  earnings?: Array<{ ticker: string; event_date: string; event_type: string }>;
}

export interface TerminalAutoScanStatus {
  config?: {
    enabled: boolean;
    interval_minutes: number;
    universe: string;
  };
  runtime?: {
    cycles_completed?: number;
    last_scan_at_ist?: string | null;
    last_summary?: {
      short_term_count?: number;
      long_term_count?: number;
      symbols_ok?: number;
      total_symbols?: number;
    } | null;
  };
  queued_orders_count?: number;
  recent_alerts_count?: number;
}

export interface TerminalPaperStats {
  total_trades: number;
  active: number;
  live_summary?: {
    active_count: number;
    closed_count: number;
    capital_deployed_inr: number;
    unrealized_pnl_inr: number;
    unrealized_pnl_pct: number;
    realized_pnl_inr: number;
    net_pnl_inr: number;
    closed_win_rate: number;
  };
}

export interface SelectedSymbolMeta {
  ticker: string;
  price?: number | null;
  changePct?: number | null;
  rsi?: number | null;
  sector?: string | null;
  direction?: string | null;
  score?: number | null;
  tradePlan?: {
    entry?: number | null;
    stopLoss?: number | null;
    target1?: number | null;
    target2?: number | null;
    rrRatio?: number | null;
  };
  supportResistance?: {
    support?: number;
    resistance?: number;
  };
  orderBlock?: TerminalOrderBlock | null;
  flow?: TerminalFlowConfluence | null;
  swing?: TerminalSwingForecast | null;
}

export type { WatchlistItem, MarketStatus };
