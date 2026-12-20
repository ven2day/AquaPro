/**
 * indicators.ts
 *
 * Thin API client types & fetcher for backend-computed chart indicators.
 * All indicator math is owned canonically by `aquapro/indicators.py` and served
 * via POST /api/market-data/indicators (no client-side @debut/indicators).
 */

"use client";

import { fetchAPI } from "./api";

export interface Candle {
  time: number; // unix seconds
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

export interface LinePoint {
  time: number;
  value: number;
}

export interface IndicatorLine {
  label: string;
  color: string;
  data: LinePoint[];
}

export interface ChartIndicatorSpec {
  id: string;
  params?: Record<string, number | string | boolean>;
}

export async function fetchChartIndicators(
  candles: Candle[],
  indicators: ChartIndicatorSpec[],
): Promise<Record<string, IndicatorLine[]>> {
  if (!candles.length || !indicators.length) return {};
  try {
    const res = await fetchAPI<{ series?: Record<string, IndicatorLine[]> }>(
      "/api/market-data/indicators",
      {
        method: "POST",
        body: JSON.stringify({ candles, indicators }),
      },
    );
    return res?.series ?? {};
  } catch {
    return {};
  }
}
