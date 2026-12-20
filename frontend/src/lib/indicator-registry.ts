/**
 * indicator-registry.ts
 *
 * Declarative metadata registry for the indicator picker and settings dialog.
 * Indicator series computation lives exclusively on the Python backend
 * (`aquapro/indicators.py` -> POST /api/market-data/indicators).
 */

"use client";

export type { IndicatorLine } from "./indicators";

export type IndicatorPane = "price" | "separate";
export type IndicatorCategory =
  | "Moving Averages"
  | "Momentum"
  | "Trend"
  | "Volatility"
  | "Volume";

export type ParamControl = "number" | "select" | "color" | "toggle";
export interface ParamSpec {
  key: string;
  label: string;
  control: ParamControl;
  default: number | string | boolean;
  min?: number;
  max?: number;
  step?: number;
  options?: { value: string; label: string }[];
}
export type ParamValues = Record<string, number | string | boolean>;

export const SOURCE_OPTIONS = [
  { value: "close", label: "Close" },
  { value: "open", label: "Open" },
  { value: "high", label: "High" },
  { value: "low", label: "Low" },
];
export const SMOOTH_OPTIONS = [
  { value: "none", label: "None" },
  { value: "sma", label: "SMA" },
  { value: "ema", label: "EMA" },
];

export const P_LENGTH = (d: number): ParamSpec => ({ key: "length", label: "Length", control: "number", default: d, min: 1, max: 400, step: 1 });
export const P_SOURCE: ParamSpec = { key: "source", label: "Source", control: "select", default: "close", options: SOURCE_OPTIONS };
export const P_COLOR = (d: string): ParamSpec => ({ key: "color", label: "Color", control: "color", default: d });
export const P_SMOOTH_TYPE: ParamSpec = { key: "smoothingType", label: "Smoothing Line", control: "select", default: "none", options: SMOOTH_OPTIONS };
export const P_SMOOTH_LEN: ParamSpec = { key: "smoothingLength", label: "Smoothing Length", control: "number", default: 9, min: 1, max: 200, step: 1 };

export interface IndicatorDef {
  id: string;
  name: string;
  short: string;
  category: IndicatorCategory;
  pane: IndicatorPane;
  params?: ParamSpec[];
}

export function defaultParams(def: IndicatorDef): ParamValues {
  const out: ParamValues = {};
  for (const s of def.params ?? []) out[s.key] = s.default;
  return out;
}

export function mergeParams(def: IndicatorDef, chosen?: ParamValues): ParamValues {
  return { ...defaultParams(def), ...(chosen || {}) };
}

export const INDICATORS: IndicatorDef[] = [
  { id: "sma", name: "Simple Moving Average (SMA)", short: "The average closing price over a period — smooths out day-to-day noise to show the broader direction.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_SOURCE, P_SMOOTH_TYPE, P_SMOOTH_LEN, P_COLOR("#2563eb")] },
  { id: "ema", name: "Exponential Moving Average (EMA)", short: "Like the SMA, but weights recent prices more heavily — so it reacts faster to new moves.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_SOURCE, P_SMOOTH_TYPE, P_SMOOTH_LEN, P_COLOR("#0891b2")] },
  { id: "wma", name: "Weighted Moving Average (WMA)", short: "A moving average that gives steadily more weight to recent prices than older ones.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_SOURCE, P_COLOR("#7c3aed")] },
  { id: "dema", name: "Double Exponential MA (DEMA)", short: "A smoother, lower-lag moving average designed to track price more closely than a plain EMA.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_SOURCE, P_COLOR("#db2777")] },
  { id: "bollinger", name: "Bollinger Bands", short: "A moving average with an upper and lower band. The bands widen when price swings are larger and narrow when calmer.", category: "Volatility", pane: "price", params: [P_LENGTH(20), { key: "stdDev", label: "Std Dev", control: "number", default: 2, min: 0.5, max: 5, step: 0.1 }, P_SOURCE] },
  { id: "rsi", name: "Relative Strength Index (RSI)", short: "Measures how fast price has risen or fallen, on a 0–100 scale. Often used to gauge whether a stock has moved a lot recently.", category: "Momentum", pane: "separate", params: [P_LENGTH(14), P_SOURCE, P_COLOR("#9333ea")] },
  { id: "macd", name: "MACD", short: "Compares a faster and slower moving average to show shifts in momentum. The signal line is a smoothed version of it.", category: "Momentum", pane: "separate", params: [{ key: "fast", label: "Fast Length", control: "number", default: 12, min: 1, max: 200, step: 1 }, { key: "slow", label: "Slow Length", control: "number", default: 26, min: 1, max: 400, step: 1 }, { key: "signal", label: "Signal Length", control: "number", default: 9, min: 1, max: 200, step: 1 }] },
  { id: "stochastic", name: "Stochastic Oscillator", short: "Shows where the latest close sits within the recent high–low range, on a 0–100 scale.", category: "Momentum", pane: "separate", params: [{ key: "length", label: "%K Length", control: "number", default: 14, min: 1, max: 200, step: 1 }, { key: "smooth", label: "%D Smoothing", control: "number", default: 3, min: 1, max: 50, step: 1 }] },
  { id: "roc", name: "Rate of Change (ROC)", short: "The percentage change in price over a set number of periods — a simple momentum reading.", category: "Momentum", pane: "separate", params: [P_LENGTH(12), P_COLOR("#0d9488")] },
  { id: "adx", name: "Average Directional Index (ADX)", short: "Measures how strong a trend is, not its direction, on a 0–100 scale. Higher means a stronger trend. For up vs down pressure, add the DMI indicator.", category: "Trend", pane: "separate", params: [P_LENGTH(14), { key: "showDI", label: "Show +DI / −DI", control: "toggle", default: false }, P_COLOR("#dc2626")] },
  { id: "atr", name: "Average True Range (ATR)", short: "The average size of recent price ranges — a measure of how much a stock typically moves, i.e. its volatility.", category: "Volatility", pane: "separate", params: [P_LENGTH(14), P_COLOR("#ea580c")] },
  { id: "vwma", name: "Volume Weighted MA (VWMA)", short: "A moving average that gives more weight to days with higher trading volume — so busier days shape the line more.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_COLOR("#0ea5e9")] },
  { id: "supertrend", name: "SuperTrend", short: "A line that sits below or above price to help visualise the current trend direction. It flips sides as the trend changes.", category: "Trend", pane: "price", params: [P_LENGTH(10), { key: "mult", label: "Multiplier", control: "number", default: 3, min: 0.5, max: 10, step: 0.5 }, P_COLOR("#9333ea")] },
  { id: "psar", name: "Parabolic SAR", short: "A series of dots that trail the price, used to visualise trend direction and where it may be pausing or reversing.", category: "Trend", pane: "price", params: [P_COLOR("#e11d48")] },
  { id: "keltner", name: "Keltner Channel", short: "A moving-average channel based on volatility (ATR). Price tends to stay within the bands; moves outside can signal strong momentum.", category: "Volatility", pane: "price", params: [P_LENGTH(20)] },
  { id: "cci", name: "Commodity Channel Index (CCI)", short: "Measures how far price has moved from its recent average. Large positive or negative readings show unusually strong moves.", category: "Momentum", pane: "separate", params: [P_LENGTH(20), P_COLOR("#0d9488")] },
  { id: "cmo", name: "Chande Momentum Oscillator (CMO)", short: "A momentum reading from −100 to +100 that compares recent gains and losses. Extremes show strong one-sided moves.", category: "Momentum", pane: "separate", params: [P_LENGTH(14), P_COLOR("#7c3aed")] },
  { id: "trix", name: "TRIX", short: "A smoothed momentum line that filters out small wiggles, used to study the underlying direction of momentum.", category: "Momentum", pane: "separate", params: [P_LENGTH(15), P_COLOR("#2563eb")] },
  { id: "momentum", name: "Momentum", short: "The simplest momentum measure — how much the price has changed over a set number of periods.", category: "Momentum", pane: "separate", params: [P_LENGTH(10), P_COLOR("#db2777")] },
  { id: "mfi", name: "Money Flow Index (MFI)", short: "Like RSI but factoring in volume — a 0–100 reading of buying vs selling pressure based on price and how much traded.", category: "Momentum", pane: "separate", params: [P_LENGTH(14), P_COLOR("#16a34a")] },
  { id: "aroon", name: "Aroon", short: "Two lines (0–100) measuring how recently the highest high and lowest low occurred — used to gauge trend strength and direction.", category: "Trend", pane: "separate", params: [P_LENGTH(14)] },
  { id: "vortex", name: "Vortex Indicator", short: "Two lines capturing upward vs downward movement. When one crosses above the other, it can mark a shift in trend direction.", category: "Trend", pane: "separate", params: [P_LENGTH(14)] },
  { id: "obv", name: "On-Balance Volume (OBV)", short: "A running total that adds volume on up days and subtracts it on down days — used to see whether volume is flowing in or out.", category: "Volume", pane: "separate", params: [P_COLOR("#0891b2")] },
  { id: "dpo", name: "Detrended Price Oscillator (DPO)", short: "Strips out the longer-term trend to highlight shorter price cycles — useful for spotting rhythm in the ups and downs.", category: "Momentum", pane: "separate", params: [P_LENGTH(20), P_COLOR("#7c3aed")] },
  { id: "coppock", name: "Coppock Curve", short: "A slow momentum curve, traditionally used on long-term charts to study major shifts in direction.", category: "Momentum", pane: "separate", params: [P_COLOR("#2563eb")] },
  { id: "ultimate", name: "Ultimate Oscillator", short: "Blends short, medium and long-term momentum into one 0–100 line, aiming to reduce false signals from any single timeframe.", category: "Momentum", pane: "separate", params: [P_COLOR("#9333ea")] },
  { id: "awesome", name: "Awesome Oscillator (AO)", short: "Compares recent momentum to a longer average, shown as a histogram-style line around zero — a quick read on momentum shifts.", category: "Momentum", pane: "separate", params: [P_COLOR("#0d9488")] },
  { id: "accelerator", name: "Accelerator Oscillator (AC)", short: "Measures whether momentum itself is speeding up or slowing down — an early read on changes in the pace of a move.", category: "Momentum", pane: "separate", params: [P_COLOR("#db2777")] },
  { id: "kst", name: "Know Sure Thing (KST)", short: "Combines several rate-of-change readings into one smoothed momentum line with a signal line.", category: "Momentum", pane: "separate" },
  { id: "tsi", name: "True Strength Index (TSI)", short: "A smoothed momentum oscillator with a signal line, used to study the strength and direction of price moves.", category: "Momentum", pane: "separate" },
  { id: "rvi", name: "Relative Vigour Index (RVI)", short: "Compares where price closes relative to its open over time, with a signal line — a read on the conviction behind moves.", category: "Momentum", pane: "separate" },
  { id: "fisher", name: "Fisher Transform", short: "Sharpens price turning points into clearer peaks and troughs, with a trigger line, to highlight potential reversals.", category: "Momentum", pane: "separate" },
  { id: "smi", name: "SMI Ergodic", short: "A smoothed momentum oscillator (a refined version of the Stochastic Momentum Index) with a signal line.", category: "Momentum", pane: "separate" },
  { id: "massindex", name: "Mass Index", short: "Watches the high–low range expanding and contracting — used to spot potential reversals when volatility bulges.", category: "Volatility", pane: "separate", params: [P_COLOR("#ea580c")] },
  { id: "choppiness", name: "Choppiness Index", short: "A 0–100 reading of whether the market is trending (low) or moving sideways and choppy (high). It shows condition, not direction.", category: "Volatility", pane: "separate", params: [P_LENGTH(14), P_COLOR("#64748b")] },
  { id: "elderray", name: "Elder Ray (Bull/Bear Power)", short: "Two lines showing buying power (bull) and selling power (bear) relative to an average — a read on which side is in control.", category: "Trend", pane: "separate" },
  { id: "bullbear", name: "Bull Bear Power", short: "A single line summarising whether buyers or sellers have the upper hand relative to a recent average.", category: "Trend", pane: "separate", params: [P_LENGTH(13), P_COLOR("#0891b2")] },
  { id: "forceindex", name: "Force Index", short: "Combines price change and volume to measure the power behind a move — bigger moves on bigger volume read stronger.", category: "Volume", pane: "separate", params: [P_COLOR("#7c3aed")] },
  { id: "eom", name: "Ease of Movement", short: "Relates price change to volume to show how 'easily' price is moving — high values mean price rises on light volume.", category: "Volume", pane: "separate", params: [P_COLOR("#0d9488")] },
  { id: "chaikinosc", name: "Chaikin Oscillator", short: "Tracks the momentum of money flowing in and out (accumulation vs distribution) using price and volume together.", category: "Volume", pane: "separate", params: [P_COLOR("#2563eb")] },
  { id: "pvt", name: "Price Volume Trend (PVT)", short: "A cumulative line combining price change and volume — similar to OBV but weighting by how much price moved.", category: "Volume", pane: "separate", params: [P_COLOR("#db2777")] },
  { id: "hma", name: "Hull Moving Average (HMA)", short: "A moving average designed to be very responsive while staying smooth — it hugs price closely with little lag.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_COLOR("#2563eb")] },
  { id: "tema", name: "Triple Exponential MA (TEMA)", short: "An even lower-lag moving average than DEMA, built to track fast-moving price closely.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_COLOR("#0891b2")] },
  { id: "alma", name: "Arnaud Legoux MA (ALMA)", short: "A moving average that balances smoothness and responsiveness using a weighting curve, aiming to reduce lag and noise.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_COLOR("#7c3aed")] },
  { id: "smma", name: "Smoothed Moving Average (SMMA)", short: "A heavily smoothed moving average that reacts slowly — good for seeing the longer-term direction without noise.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_COLOR("#db2777")] },
  { id: "mcginley", name: "McGinley Dynamic", short: "An adaptive moving average that speeds up and slows down with the market, aiming to track price more steadily than a fixed MA.", category: "Moving Averages", pane: "price", params: [P_LENGTH(14), P_COLOR("#ea580c")] },
  { id: "lsma", name: "Least Squares MA (LSMA)", short: "A moving average based on a best-fit line through recent prices — it leans into the current direction of the trend.", category: "Moving Averages", pane: "price", params: [P_LENGTH(20), P_COLOR("#16a34a")] },
  { id: "donchian", name: "Donchian Channel", short: "Bands tracing the highest high and lowest low over a period. Price reaching a band shows a new short-term extreme.", category: "Volatility", pane: "price", params: [P_LENGTH(20)] },
  { id: "envelopes", name: "Envelopes", short: "Bands set a fixed percentage above and below a moving average — a simple way to frame how far price has stretched.", category: "Volatility", pane: "price", params: [P_LENGTH(20)] },
  { id: "histvol", name: "Historical Volatility", short: "Measures how much the price has fluctuated recently, as a percentage — higher means bigger, faster swings.", category: "Volatility", pane: "separate", params: [P_COLOR("#ea580c")] },
  { id: "dmi", name: "Directional Movement Index (DMI)", short: "The +DI and −DI lines showing upward vs downward pressure. When +DI is above −DI, buyers are more in control, and vice versa.", category: "Trend", pane: "separate", params: [P_LENGTH(14)] },
  { id: "klinger", name: "Klinger Oscillator", short: "Tracks long-term money flow versus short-term, using price and volume, with a signal line — a read on accumulation vs distribution.", category: "Volume", pane: "separate" },
];

export const INDICATOR_BY_ID = Object.fromEntries(
  INDICATORS.map((i) => [i.id, i])
) as Record<string, IndicatorDef>;

export interface IndicatorPreset {
  id: string;
  name: string;
  description: string;
  indicatorIds: string[];
}

export const INDICATOR_PRESETS: IndicatorPreset[] = [
  { id: "trend", name: "Trend View", description: "Moving averages plus ADX — a common way to look at the broader direction and how strong it is.", indicatorIds: ["ema", "sma", "adx"] },
  { id: "momentum", name: "Momentum View", description: "RSI, MACD and Stochastic together — a typical set for studying how price momentum is behaving.", indicatorIds: ["rsi", "macd", "stochastic"] },
  { id: "volatility", name: "Volatility View", description: "Bollinger Bands with ATR — a way to see how much the price is swinging around its average.", indicatorIds: ["bollinger", "atr"] },
];
