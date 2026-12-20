"use client";

import { useState } from "react";
import { Activity } from "lucide-react";

export type SignalLedgerRow = {
  symbol?: string;
  strategy_id: string;
  strategy_name: string;
  bar_idx: number;
  date: string;
  signal: "BUY" | "SELL";
  entry_price: number;
  exit_price_5d?: number | null;
  exit_price_10d?: number | null;
  exit_price_20d?: number | null;
  dir_ret_5d_pct?: number | null;
  dir_ret_10d_pct?: number | null;
  dir_ret_20d_pct?: number | null;
  detail: string;
  outcome: "WIN" | "LOSS" | "OPEN";
};

export function SignalHistoryChart({
  series,
  signals,
  horizon,
  strategyName,
}: {
  series: Array<{ d: string; c: number }>;
  signals: SignalLedgerRow[];
  horizon: 5 | 10 | 20;
  strategyName: string;
}) {
  const [hovered, setHovered] = useState<SignalLedgerRow | null>(null);

  if (series.length < 5) {
    return (
      <div className="h-56 rounded-lg border flex items-center justify-center text-xs text-muted-foreground">
        Not enough price bars for signal chart in this period.
      </div>
    );
  }

  const W = 1280;
  const H = 360;
  const PAD_L = 50;
  const PAD_R = 16;
  const PAD_T = 22;
  const PAD_B = 26;
  const plotW = W - PAD_L - PAD_R;
  const plotH = H - PAD_T - PAD_B;

  const prices = series.map((p) => p.c);
  const lo = Math.min(...prices);
  const hi = Math.max(...prices);
  const span = Math.max(hi - lo, hi * 0.02, 1e-6);
  const yMin = lo - span * 0.08;
  const yMax = hi + span * 0.08;

  const xOf = (i: number) => PAD_L + (i / Math.max(1, series.length - 1)) * plotW;
  const yOf = (p: number) => PAD_T + ((yMax - p) / Math.max(1e-6, yMax - yMin)) * plotH;

  const pathD = series
    .map((pt, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(pt.c).toFixed(1)}`)
    .join(" ");
  const areaD = `${pathD} L${xOf(series.length - 1).toFixed(1)},${(PAD_T + plotH).toFixed(1)} L${PAD_L},${(PAD_T + plotH).toFixed(1)} Z`;

  const indexByDate = new Map(series.map((pt, i) => [pt.d, i]));
  const plottedSignals = signals
    .map((s) => {
      const idx = indexByDate.get(s.date);
      return idx != null ? { row: s, idx } : null;
    })
    .filter((x): x is { row: SignalLedgerRow; idx: number } => x !== null);

  const yTicks = [yMin + (yMax - yMin) * 0.15, (yMin + yMax) * 0.5, yMax - (yMax - yMin) * 0.15];
  const dateIdxs = [0, Math.floor(series.length * 0.33), Math.floor(series.length * 0.66), series.length - 1];
  const retKey = `dir_ret_${horizon}d_pct` as const;

  const fmtPct = (v?: number | null) =>
    v == null || Number.isNaN(v) ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;

  return (
    <div className="rounded-lg border bg-card/60 p-3 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="font-semibold flex items-center gap-2">
          <Activity className="h-4 w-4 text-primary" />
          <span>{strategyName}: Historical Signals vs. Actual Price</span>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono text-muted-foreground">
          <span className="inline-flex items-center gap-1">
            <span className="inline-block w-2.5 h-2.5 rounded-full bg-emerald-500" /> BUY Hit
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block w-2.5 h-2.5 rounded-full bg-sky-500" /> SELL Hit
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block w-2.5 h-2.5 rounded-full border-2 border-rose-500 bg-background" /> Miss
          </span>
        </div>
      </div>

      {hovered && (
        <div className="rounded border bg-muted/40 px-2.5 py-1.5 text-xs font-mono flex flex-wrap items-center justify-between gap-2">
          <span>
            <strong>{hovered.date}</strong> · {hovered.signal} @ ₹{hovered.entry_price} ·{" "}
            <span className="text-muted-foreground font-sans">{hovered.detail}</span>
          </span>
          <span className={hovered.outcome === "WIN" ? "text-emerald-500 font-bold" : "text-rose-500 font-bold"}>
            {horizon}D Result: {fmtPct(hovered[retKey])} ({hovered.outcome === "WIN" ? "HIT" : "MISS"})
          </span>
        </div>
      )}

      <div className="w-full overflow-x-auto">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[600px] h-80 sm:h-[360px] select-none">
          <defs>
            <linearGradient id="sigHistGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#3b82f6" stopOpacity="0.18" />
              <stop offset="100%" stopColor="#3b82f6" stopOpacity="0.01" />
            </linearGradient>
          </defs>

          {yTicks.map((val, i) => (
            <g key={i}>
              <line
                x1={PAD_L}
                y1={yOf(val)}
                x2={W - PAD_R}
                y2={yOf(val)}
                stroke="currentColor"
                strokeOpacity="0.08"
                strokeDasharray="4 4"
              />
              <text
                x={PAD_L - 6}
                y={yOf(val) + 3}
                textAnchor="end"
                fontSize="10"
                className="fill-muted-foreground font-mono"
              >
                ₹{Math.round(val)}
              </text>
            </g>
          ))}

          <path d={areaD} fill="url(#sigHistGrad)" />
          <path d={pathD} fill="none" stroke="#60a5fa" strokeWidth="1.8" />

          {dateIdxs.map((di) => (
            <text
              key={di}
              x={xOf(di)}
              y={H - 6}
              textAnchor={di === 0 ? "start" : di === series.length - 1 ? "end" : "middle"}
              fontSize="10"
              className="fill-muted-foreground font-mono"
            >
              {series[di]?.d}
            </text>
          ))}

          {plottedSignals.map(({ row, idx }, i) => {
            const cx = xOf(idx);
            const cy = yOf(series[idx].c);
            const isWin = row.outcome === "WIN";
            const isBuy = row.signal === "BUY";
            const color = isWin ? (isBuy ? "#10b981" : "#0ea5e9") : "#f43f5e";
            const pts = isBuy
              ? `${cx},${cy - 7} ${cx - 5.5},${cy + 4} ${cx + 5.5},${cy + 4}`
              : `${cx},${cy + 7} ${cx - 5.5},${cy - 4} ${cx + 5.5},${cy - 4}`;

            return (
              <g
                key={`${row.date}-${i}`}
                className="cursor-pointer"
                onMouseEnter={() => setHovered(row)}
                onClick={() => setHovered(row)}
              >
                <polygon
                  points={pts}
                  fill={isWin ? color : "#090d14"}
                  stroke={color}
                  strokeWidth="1.8"
                />
                <circle cx={cx} cy={cy} r={10} fill="transparent" />
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
