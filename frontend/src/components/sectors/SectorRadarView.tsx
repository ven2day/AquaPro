"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { getSectorRadar, getSectorRadarDrilldown } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { errorMessage } from "@/lib/utils";
import {
  AlertTriangle,
  ArrowUpRight,
  Compass,
  Flame,
  Loader2,
  Radar,
  RefreshCw,
  Search,
  TrendingDown,
  TrendingUp,
} from "lucide-react";

type Quadrant = "LEADING" | "IMPROVING" | "WEAKENING" | "LAGGING";
type Horizon = "TODAY" | "TOMORROW" | "FEW_DAYS" | "COOLING" | "AVOID";

interface TrailPoint {
  rs_ratio: number;
  rs_momentum: number;
  days_ago?: number;
}

interface RRGBlock {
  rs_ratio: number;
  rs_momentum: number;
  quadrant: Quadrant;
  heading: string;
  rs_ratio_delta_5d: number;
  rs_momentum_delta_5d: number;
  trail: TrailPoint[];
}

interface StockPick {
  symbol: string;
  sector_slug: string;
  sector: string;
  last_price: number;
  day_change_pct: number;
  ret_5d_pct: number;
  ret_20d_pct: number;
  above_20dma: boolean;
  above_50dma: boolean;
  dist_52w_high_pct: number;
  rsi_14: number;
  vol_ratio: number;
  mansfield_rs_pct: number | null;
  deliv_zscore: number | null;
  deliv_pct: number | null;
  up_score: number;
  down_score: number;
  outlook: "STRONG_UP" | "EARLY_UP" | "NEUTRAL" | "RISK_DOWN";
  setup_type: string;
  reason: string;
  rrg?: RRGBlock | null;
}

interface SectorRadarItem {
  slug: string;
  name: string;
  short_name: string;
  stocks_count: number;
  potential_score: number;
  horizon: Horizon;
  horizon_label: string;
  quadrant: Quadrant;
  heading: string;
  rs_ratio: number;
  rs_momentum: number;
  rs_ratio_delta_5d: number;
  rs_momentum_delta_5d: number;
  trail: TrailPoint[];
  ret_1d_pct: number;
  ret_5d_pct: number;
  ret_20d_pct: number;
  rs_vs_nifty_20d: number;
  pct_above_20dma: number;
  pct_above_50dma: number;
  adv_count: number;
  dec_count: number;
  adv_pct: number;
  avg_deliv_zscore: number;
  top_up_stocks: StockPick[];
  top_down_stocks: StockPick[];
  stocks?: StockPick[];
}

interface SummaryBucketItem {
  slug: string;
  short_name: string;
  potential_score: number;
  quadrant: Quadrant;
  ret_1d_pct: number;
  ret_5d_pct: number;
  top_picks: string[];
}

interface SectorRadarOverview {
  generated_at_ist: string;
  market_open: boolean;
  benchmark: string;
  nifty_ret_20d: number;
  sectors_count: number;
  summary_buckets: {
    today: SummaryBucketItem[];
    tomorrow: SummaryBucketItem[];
    few_days: SummaryBucketItem[];
    avoid: SummaryBucketItem[];
  };
  sectors: SectorRadarItem[];
}

function quadrantBadgeClass(q: Quadrant): string {
  switch (q) {
    case "LEADING":
      return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/35";
    case "IMPROVING":
      return "bg-sky-500/15 text-sky-700 dark:text-sky-300 border border-sky-500/35";
    case "WEAKENING":
      return "bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-amber-500/35";
    default:
      return "bg-rose-500/15 text-rose-700 dark:text-rose-300 border border-rose-500/35";
  }
}

function outlookBadgeClass(o: string): string {
  switch (o) {
    case "STRONG_UP":
      return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/35";
    case "EARLY_UP":
      return "bg-sky-500/15 text-sky-700 dark:text-sky-300 border border-sky-500/35";
    case "RISK_DOWN":
      return "bg-rose-500/15 text-rose-700 dark:text-rose-300 border border-rose-500/35";
    default:
      return "bg-muted text-muted-foreground border border-border";
  }
}

function pnlClass(v: number | null | undefined): string {
  return Number(v || 0) >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400";
}

type RRGNode = {
  id: string;
  label: string;
  quadrant: Quadrant;
  heading: string;
  rs_ratio: number;
  rs_momentum: number;
  d_ratio: number;
  d_mom: number;
  trail: TrailPoint[];
  ret_1d: number;
  ret_5d: number;
  subtitle: string;
  advice: string;
  href?: string;
};

function headingArrow(heading: string): string {
  switch (heading) {
    case "ROTATING_NE":
      return "Rotating NE ↗";
    case "TURNING_UP":
      return "Turning Up ↑";
    case "COOLING":
      return "Cooling Down ↓";
    case "ROTATING_SW":
      return "Rotating SW ↙";
    default:
      return "Steady →";
  }
}

function quadrantAdvice(q: Quadrant, heading: string): string {
  if (q === "IMPROVING") {
    return heading === "TURNING_UP" || heading === "ROTATING_NE"
      ? "Early rotation turn — beaten-down group gaining momentum vs NIFTY. Watch top Improving/Breakout stocks BEFORE headline move."
      : "In Improving quadrant — momentum above 100 while trend is still catching up.";
  }
  if (q === "LEADING") {
    return heading === "COOLING" || heading === "ROTATING_SW"
      ? "Still Leading NIFTY, but rotation speed is slowing — protect profits and avoid chasing extended spikes."
      : "Confirmed market leader (trend + momentum both > 100) — ideal for buying pullbacks in leader stocks.";
  }
  if (q === "WEAKENING") {
    return "Trend still > 100 from prior gains, but momentum has dropped below 100 — money is rotating out.";
  }
  return "Both trend and momentum lag NIFTY (< 100) — avoid fresh long entries unless selective turnaround.";
}

function RRGChart({
  sectors,
  drillSector,
  selectedSlug,
  hoveredSlug,
  onSelectSector,
  onHoverSlug,
}: {
  sectors: SectorRadarItem[];
  drillSector: SectorRadarItem | null;
  selectedSlug: string;
  hoveredSlug: string | null;
  onSelectSector: (slug: string) => void;
  onHoverSlug: (slug: string | null) => void;
}) {
  const router = useRouter();
  const [viewMode, setViewMode] = useState<"SECTORS" | "STOCKS">("SECTORS");
  const [quadFilter, setQuadFilter] = useState<"ALL" | Quadrant>("ALL");
  const [autoZoom, setAutoZoom] = useState(true);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);

  const nodes: RRGNode[] = useMemo(() => {
    if (viewMode === "STOCKS" && drillSector) {
      const sourceStocks = drillSector.stocks || drillSector.top_up_stocks || [];
      // Show top bullish + top bearish stocks with valid RRG so chart stays readable (~16 stocks max)
      const pickedMap = new Map<string, StockPick>();
      for (const st of [...drillSector.top_up_stocks.slice(0, 10), ...drillSector.top_down_stocks.slice(0, 6), ...sourceStocks]) {
        if (st.rrg && !pickedMap.has(st.symbol)) {
          pickedMap.set(st.symbol, st);
        }
        if (pickedMap.size >= 16) break;
      }
      return Array.from(pickedMap.values())
        .map((st) => {
          const r = st.rrg!;
          return {
            id: st.symbol,
            label: st.symbol,
            quadrant: r.quadrant,
            heading: r.heading,
            rs_ratio: r.rs_ratio,
            rs_momentum: r.rs_momentum,
            d_ratio: r.rs_ratio_delta_5d,
            d_mom: r.rs_momentum_delta_5d,
            trail: r.trail || [],
            ret_1d: st.day_change_pct,
            ret_5d: st.ret_5d_pct,
            subtitle: `${st.setup_type} · Up ${st.up_score} / Down ${st.down_score}`,
            advice: st.reason || quadrantAdvice(r.quadrant, r.heading),
            href: `/technicals?symbol=${encodeURIComponent(st.symbol)}`,
          };
        })
        .filter((n) => quadFilter === "ALL" || n.quadrant === quadFilter);
    }

    return sectors
      .map((s) => ({
        id: s.slug,
        label: s.short_name,
        quadrant: s.quadrant,
        heading: s.heading,
        rs_ratio: s.rs_ratio,
        rs_momentum: s.rs_momentum,
        d_ratio: s.rs_ratio_delta_5d,
        d_mom: s.rs_momentum_delta_5d,
        trail: s.trail || [],
        ret_1d: s.ret_1d_pct,
        ret_5d: s.ret_5d_pct,
        subtitle: `Breadth ${s.pct_above_20dma.toFixed(0)}% >20DMA · Score ${s.potential_score} · Picks: ${s.top_up_stocks
          .slice(0, 3)
          .map((x) => x.symbol)
          .join(", ")}`,
        advice: quadrantAdvice(s.quadrant, s.heading),
      }))
      .filter((n) => quadFilter === "ALL" || n.quadrant === quadFilter);
  }, [viewMode, drillSector, sectors, quadFilter]);

  // Dynamic symmetric bounds around 100.0 so nodes are never tiny or overlapping at the center
  const { minX, maxX, minY, maxY, ticksX, ticksY } = useMemo(() => {
    if (!autoZoom || nodes.length === 0) {
      return {
        minX: 93,
        maxX: 107,
        minY: 93,
        maxY: 107,
        ticksX: [94, 97, 100, 103, 106],
        ticksY: [94, 97, 100, 103, 106],
      };
    }
    let maxDevX = 1.6;
    let maxDevY = 1.6;
    for (const nd of nodes) {
      maxDevX = Math.max(maxDevX, Math.abs(nd.rs_ratio - 100));
      maxDevY = Math.max(maxDevY, Math.abs(nd.rs_momentum - 100));
      for (const t of nd.trail) {
        maxDevX = Math.max(maxDevX, Math.abs(t.rs_ratio - 100));
        maxDevY = Math.max(maxDevY, Math.abs(t.rs_momentum - 100));
      }
    }
    const spanX = Math.min(10, Math.ceil((maxDevX * 1.22) * 2) / 2);
    const spanY = Math.min(10, Math.ceil((maxDevY * 1.22) * 2) / 2);
    const stepX = spanX <= 3 ? 1 : spanX <= 6 ? 2 : 3;
    const stepY = spanY <= 3 ? 1 : spanY <= 6 ? 2 : 3;
    return {
      minX: 100 - spanX,
      maxX: 100 + spanX,
      minY: 100 - spanY,
      maxY: 100 + spanY,
      ticksX: [100 - stepX * 2, 100 - stepX, 100, 100 + stepX, 100 + stepX * 2].filter(
        (v) => v > 100 - spanX && v < 100 + spanX,
      ),
      ticksY: [100 - stepY * 2, 100 - stepY, 100, 100 + stepY, 100 + stepY * 2].filter(
        (v) => v > 100 - spanY && v < 100 + spanY,
      ),
    };
  }, [nodes, autoZoom]);

  const W = 620;
  const H = 430;
  const padL = 42;
  const padR = 24;
  const padT = 26;
  const padB = 38;

  const toX = (val: number) => {
    const clamped = Math.max(minX, Math.min(maxX, val));
    return padL + ((clamped - minX) / (maxX - minX)) * (W - padL - padR);
  };
  const toY = (val: number) => {
    const clamped = Math.max(minY, Math.min(maxY, val));
    return H - padB - ((clamped - minY) / (maxY - minY)) * (H - padT - padB);
  };

  const cx = toX(100);
  const cy = toY(100);

  // De-overlap labels cleanly when two dots sit near the same pixel coordinates
  const placedNodes = useMemo(() => {
    const raw = nodes.map((nd) => ({
      node: nd,
      px: toX(nd.rs_ratio),
      py: toY(nd.rs_momentum),
      lx: toX(nd.rs_ratio) + (toX(nd.rs_ratio) > W - 110 ? -9 : 9),
      ly: toY(nd.rs_momentum) + 3,
      anchorEnd: toX(nd.rs_ratio) > W - 110,
    }));
    raw.sort((a, b) => a.ly - b.ly);
    for (let i = 1; i < raw.length; i++) {
      for (let j = 0; j < i; j++) {
        if (Math.abs(raw[i].lx - raw[j].lx) < 72 && Math.abs(raw[i].ly - raw[j].ly) < 12) {
          raw[i].ly = Math.min(H - padB - 10, raw[j].ly + 12);
        }
      }
      raw[i].ly = Math.max(padT + 14, Math.min(H - padB - 10, raw[i].ly));
    }
    if (raw[0]) {
      raw[0].ly = Math.max(padT + 14, Math.min(H - padB - 10, raw[0].ly));
    }
    return raw;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, minX, maxX, minY, maxY]);

  const activeFocusId = hoveredNodeId || (viewMode === "SECTORS" ? hoveredSlug || selectedSlug : nodes[0]?.id || null);
  const inspectedNode = nodes.find((n) => n.id === activeFocusId) || nodes[0] || null;

  return (
    <div className="space-y-2.5">
      {/* Controls Bar: Sector vs Intra-Sector Stocks + Quadrant Filter + Zoom */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1">
          <Button
            type="button"
            size="sm"
            variant={viewMode === "SECTORS" ? "default" : "outline"}
            className="h-6 px-2 text-[11px]"
            onClick={() => setViewMode("SECTORS")}
          >
            15 Sectors
          </Button>
          {drillSector && (
            <Button
              type="button"
              size="sm"
              variant={viewMode === "STOCKS" ? "default" : "outline"}
              className="h-6 px-2 text-[11px]"
              onClick={() => setViewMode("STOCKS")}
            >
              Stocks in {drillSector.short_name}
            </Button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1">
          {(["ALL", "IMPROVING", "LEADING", "WEAKENING", "LAGGING"] as const).map((q) => (
            <Button
              key={q}
              type="button"
              size="sm"
              variant={quadFilter === q ? "default" : "outline"}
              className="h-6 px-2 text-[10px]"
              onClick={() => setQuadFilter(q)}
            >
              {q === "ALL" ? "All" : q[0] + q.slice(1).toLowerCase()}
            </Button>
          ))}
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-6 px-2 text-[10px]"
            onClick={() => setAutoZoom((v) => !v)}
          >
            {autoZoom ? "Auto-Zoom" : "Wide"}
          </Button>
        </div>
      </div>

      {/* SVG Canvas */}
      <div className="w-full overflow-x-auto">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[540px] h-auto max-h-[430px] select-none rounded-lg border bg-background">
          <defs>
            {(
              [
                ["LEADING", "#10b981"],
                ["IMPROVING", "#0ea5e9"],
                ["WEAKENING", "#f59e0b"],
                ["LAGGING", "#f43f5e"],
              ] as const
            ).map(([qName, col]) => (
              <marker
                key={qName}
                id={`arrow-${qName}`}
                viewBox="0 0 8 8"
                refX="6"
                refY="4"
                markerWidth="5"
                markerHeight="5"
                orient="auto-start-reverse"
              >
                <path d="M 0 1 L 7 4 L 0 7 z" fill={col} />
              </marker>
            ))}
          </defs>

          {/* 4 RRG Quadrants */}
          <rect x={padL} y={padT} width={cx - padL} height={cy - padT} fill="rgba(14,165,233,0.08)" />
          <rect x={cx} y={padT} width={W - padR - cx} height={cy - padT} fill="rgba(16,185,129,0.08)" />
          <rect x={padL} y={cy} width={cx - padL} height={H - padB - cy} fill="rgba(244,63,94,0.07)" />
          <rect x={cx} y={cy} width={W - padR - cx} height={H - padB - cy} fill="rgba(245,158,11,0.08)" />

          {/* Grid Ticks */}
          {ticksX.map((tx) => {
            const gx = toX(tx);
            const isCenter = tx === 100;
            return (
              <g key={`gx-${tx}`}>
                <line
                  x1={gx}
                  y1={padT}
                  x2={gx}
                  y2={H - padB}
                  stroke="currentColor"
                  strokeOpacity={isCenter ? 0.35 : 0.08}
                  strokeDasharray={isCenter ? "4 4" : undefined}
                />
                <text x={gx} y={H - padB + 12} fontSize="9.5" textAnchor="middle" fill="currentColor" opacity={0.6}>
                  {tx}
                </text>
              </g>
            );
          })}
          {ticksY.map((ty) => {
            const gy = toY(ty);
            const isCenter = ty === 100;
            return (
              <g key={`gy-${ty}`}>
                <line
                  x1={padL}
                  y1={gy}
                  x2={W - padR}
                  y2={gy}
                  stroke="currentColor"
                  strokeOpacity={isCenter ? 0.35 : 0.08}
                  strokeDasharray={isCenter ? "4 4" : undefined}
                />
                <text x={padL - 6} y={gy + 3} fontSize="9.5" textAnchor="end" fill="currentColor" opacity={0.6}>
                  {ty}
                </text>
              </g>
            );
          })}

          {/* Quadrant Headings */}
          <text x={padL + 8} y={padT + 15} fontSize="10.5" fontWeight="700" fill="#0284c7">
            IMPROVING (Early Buy Zone ↑)
          </text>
          <text x={W - padR - 8} y={padT + 15} fontSize="10.5" fontWeight="700" textAnchor="end" fill="#059669">
            LEADING (Strongest →)
          </text>
          <text x={padL + 8} y={H - padB - 7} fontSize="10.5" fontWeight="700" fill="#e11d48">
            LAGGING (Avoid ↓)
          </text>
          <text x={W - padR - 8} y={H - padB - 7} fontSize="10.5" fontWeight="700" textAnchor="end" fill="#d97706">
            WEAKENING (Trim ↘)
          </text>

          {/* Axis Labels */}
          <text x={(padL + W - padR) / 2} y={H - 6} fontSize="10" fontWeight="600" textAnchor="middle" fill="currentColor" opacity={0.7}>
            RS-Ratio vs NIFTY 50 (Trend Strength) →
          </text>
          <text
            x={13}
            y={(padT + H - padB) / 2}
            fontSize="10"
            fontWeight="600"
            textAnchor="middle"
            fill="currentColor"
            opacity={0.7}
            transform={`rotate(-90 13 ${(padT + H - padB) / 2})`}
          >
            RS-Momentum (Acceleration) →
          </text>

          {/* Trails & Directional Arrowhead Markers */}
          {placedNodes.map(({ node, px, py, lx, ly, anchorEnd }) => {
            const isSel = node.id === activeFocusId;
            const anyHover = Boolean(hoveredNodeId || (viewMode === "SECTORS" && hoveredSlug));
            const dimmed = anyHover && !isSel;
            const color =
              node.quadrant === "LEADING"
                ? "#10b981"
                : node.quadrant === "IMPROVING"
                  ? "#0ea5e9"
                  : node.quadrant === "WEAKENING"
                    ? "#f59e0b"
                    : "#f43f5e";

            const tPoints = node.trail || [];
            const ptsStr = tPoints.map((t) => `${toX(t.rs_ratio)},${toY(t.rs_momentum)}`).join(" ");

            return (
              <g
                key={node.id}
                className="cursor-pointer transition-opacity"
                opacity={dimmed ? 0.16 : 1}
                onMouseEnter={() => {
                  setHoveredNodeId(node.id);
                  if (viewMode === "SECTORS") onHoverSlug(node.id);
                }}
                onMouseLeave={() => {
                  setHoveredNodeId(null);
                  if (viewMode === "SECTORS") onHoverSlug(null);
                }}
                onClick={() => {
                  if (viewMode === "SECTORS") {
                    onSelectSector(node.id);
                  } else if (node.href) {
                    router.push(node.href);
                  }
                }}
              >
                {tPoints.length > 1 && (
                  <>
                    <polyline
                      points={ptsStr}
                      fill="none"
                      stroke={color}
                      strokeWidth={isSel ? 2.4 : 1.4}
                      strokeOpacity={isSel ? 0.95 : 0.6}
                      markerEnd={`url(#arrow-${node.quadrant})`}
                    />
                    {tPoints.slice(0, -1).map((tp, idx) => (
                      <circle
                        key={`${node.id}-t-${idx}`}
                        cx={toX(tp.rs_ratio)}
                        cy={toY(tp.rs_momentum)}
                        r={isSel ? 2.4 : 1.7}
                        fill={color}
                        fillOpacity={0.25 + (idx / Math.max(1, tPoints.length)) * 0.55}
                      />
                    ))}
                  </>
                )}
                <circle
                  cx={px}
                  cy={py}
                  r={isSel ? 7 : 5}
                  fill={color}
                  stroke={isSel ? "#ffffff" : color}
                  strokeWidth={isSel ? 2 : 1}
                />
                <text
                  x={lx}
                  y={ly}
                  fontSize={isSel ? "11" : "9.5"}
                  fontWeight={isSel ? "700" : "500"}
                  textAnchor={anchorEnd ? "end" : "start"}
                  fill="currentColor"
                >
                  {node.label}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Live Hover / Selected Inspector */}
      {inspectedNode && (
        <div className="rounded-lg border bg-muted/35 p-2.5 text-xs space-y-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-bold text-sm">{inspectedNode.label}</span>
              <Badge className={`text-[10px] ${quadrantBadgeClass(inspectedNode.quadrant)}`}>{inspectedNode.quadrant}</Badge>
              <Badge variant="outline" className="text-[10px] font-mono">
                {headingArrow(inspectedNode.heading)}
              </Badge>
            </div>
            <div className="flex items-center gap-3 font-mono text-[11px]">
              <span>
                RS-Ratio: <strong>{inspectedNode.rs_ratio}</strong> ({inspectedNode.d_ratio >= 0 ? "+" : ""}{inspectedNode.d_ratio})
              </span>
              <span>
                RS-Mom: <strong>{inspectedNode.rs_momentum}</strong> ({inspectedNode.d_mom >= 0 ? "+" : ""}{inspectedNode.d_mom})
              </span>
            </div>
          </div>
          <p className="text-[11px] text-muted-foreground">{inspectedNode.subtitle}</p>
          <p className="text-[11px] text-foreground/90">{inspectedNode.advice}</p>
        </div>
      )}
    </div>
  );
}

function SectorRadarContent() {
  const searchParams = useSearchParams();
  const initialSlug = searchParams.get("sector") || "";

  const [overview, setOverview] = useState<SectorRadarOverview | null>(null);
  const [selectedSlug, setSelectedSlug] = useState<string>(initialSlug);
  const [hoveredSlug, setHoveredSlug] = useState<string | null>(null);
  const [drillSector, setDrillSector] = useState<SectorRadarItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [drillLoading, setDrillLoading] = useState(false);

  const [horizonFilter, setHorizonFilter] = useState<"ALL" | "TODAY" | "TOMORROW" | "FEW_DAYS" | "AVOID">("ALL");
  const [leftView, setLeftView] = useState<"RRG" | "TABLE">("RRG");
  const [rightTab, setRightTab] = useState<"PICKS" | "ALL_STOCKS">("PICKS");
  const [stockFilter, setStockFilter] = useState<"ALL" | "UP" | "DOWN">("ALL");
  const [stockSearch, setStockSearch] = useState("");
  const [secSortKey, setSecSortKey] = useState<"name" | "score" | "d1" | "d5" | "b20">("score");
  const [secSortDesc, setSecSortDesc] = useState(true);
  const [stSortKey, setStSortKey] = useState<"symbol" | "price" | "d1" | "d5" | "rs" | "deliv" | "up">("up");
  const [stSortDesc, setStSortDesc] = useState(true);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const drillSeqRef = useRef(0);

  const loadDrilldown = useCallback(async (slug: string, force = false) => {
    if (!slug) return;
    const seq = ++drillSeqRef.current;
    setDrillLoading(true);
    try {
      const res = (await getSectorRadarDrilldown(slug, force)) as { sector?: SectorRadarItem; error?: string };
      if (seq !== drillSeqRef.current) return;
      if (res.sector) {
        setDrillSector(res.sector);
      }
    } catch (e) {
      if (seq !== drillSeqRef.current) return;
      toast.error(errorMessage(e, "Failed to load sector stocks"));
    } finally {
      if (seq === drillSeqRef.current) setDrillLoading(false);
    }
  }, []);

  const loadOverview = useCallback(
    async (force = false, silent = false) => {
      if (!silent) {
        if (force) setRefreshing(true);
        else setLoading(true);
        setOverviewError(null);
      }
      try {
        const data = (await getSectorRadar(force)) as SectorRadarOverview;
        setOverview(data);
        setOverviewError(null);
        const firstSlug = data.sectors?.[0]?.slug || "";
        const target =
          selectedSlug && data.sectors?.some((s) => s.slug === selectedSlug) ? selectedSlug : firstSlug;
        setSelectedSlug(target);
        if (target) {
          void loadDrilldown(target, false);
        }
      } catch (e) {
        const msg = errorMessage(e, "Failed to compute Sector Radar");
        setOverviewError(msg);
        if (!silent) toast.error(msg);
      } finally {
        if (!silent) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [selectedSlug, loadDrilldown],
  );

  useEffect(() => {
    void loadOverview(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useVisibleInterval(() => {
    void loadOverview(false, true);
  }, 30_000);

  useEffect(() => {
    const onRefreshed = () => void loadOverview(false, true);
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [loadOverview]);

  const handleSelectSector = useCallback(
    (slug: string) => {
      setSelectedSlug(slug);
      setDrillSector((prev) => (prev?.slug === slug ? prev : null));
      if (typeof window !== "undefined") {
        const u = new URL(window.location.href);
        u.searchParams.set("sector", slug);
        window.history.replaceState(null, "", `${u.pathname}${u.search}`);
      }
      void loadDrilldown(slug, false);
    },
    [loadDrilldown],
  );

  const visibleSectors = useMemo(() => {
    const all = overview?.sectors || [];
    if (horizonFilter === "ALL") return all;
    if (horizonFilter === "AVOID") return all.filter((s) => s.horizon === "COOLING" || s.horizon === "AVOID");
    return all.filter((s) => s.horizon === horizonFilter);
  }, [overview?.sectors, horizonFilter]);

  const sortedVisibleSectors = useMemo(() => {
    const cmpNum = (a: number | null | undefined, b: number | null | undefined, desc: boolean) => {
      const av = a != null && Number.isFinite(a) ? a : null;
      const bv = b != null && Number.isFinite(b) ? b : null;
      if (av === null && bv === null) return 0;
      if (av === null) return 1;
      if (bv === null) return -1;
      return desc ? bv - av : av - bv;
    };
    return [...visibleSectors].sort((a, b) => {
      if (secSortKey === "name") {
        const c = a.short_name.localeCompare(b.short_name);
        return secSortDesc ? -c : c;
      }
      if (secSortKey === "d1") return cmpNum(a.ret_1d_pct, b.ret_1d_pct, secSortDesc);
      if (secSortKey === "d5") return cmpNum(a.ret_5d_pct, b.ret_5d_pct, secSortDesc);
      if (secSortKey === "b20") return cmpNum(a.pct_above_20dma, b.pct_above_20dma, secSortDesc);
      return cmpNum(a.potential_score, b.potential_score, secSortDesc);
    });
  }, [visibleSectors, secSortKey, secSortDesc]);

  const toggleSecSort = (key: "name" | "score" | "d1" | "d5" | "b20") => {
    if (secSortKey === key) setSecSortDesc((v) => !v);
    else {
      setSecSortKey(key);
      setSecSortDesc(key !== "name");
    }
  };

  const toggleStSort = (key: "symbol" | "price" | "d1" | "d5" | "rs" | "deliv" | "up") => {
    if (stSortKey === key) setStSortDesc((v) => !v);
    else {
      setStSortKey(key);
      setStSortDesc(key !== "symbol");
    }
  };

  const handleHorizonChange = (next: "ALL" | "TODAY" | "TOMORROW" | "FEW_DAYS" | "AVOID") => {
    setHorizonFilter(next);
    const all = overview?.sectors || [];
    const filtered =
      next === "ALL"
        ? all
        : next === "AVOID"
          ? all.filter((s) => s.horizon === "COOLING" || s.horizon === "AVOID")
          : all.filter((s) => s.horizon === next);
    if (filtered.length > 0 && !filtered.some((s) => s.slug === selectedSlug)) {
      handleSelectSector(filtered[0].slug);
    }
  };

  const activeStocks = useMemo(() => {
    const list = drillSector?.stocks || drillSector?.top_up_stocks || [];
    const q = stockSearch.trim().toUpperCase();
    const filtered = list.filter((s) => {
      if (stockFilter === "UP" && s.outlook !== "STRONG_UP" && s.outlook !== "EARLY_UP") return false;
      if (stockFilter === "DOWN" && s.outlook !== "RISK_DOWN") return false;
      if (q && !s.symbol.includes(q) && !s.setup_type.toUpperCase().includes(q)) return false;
      return true;
    });
    const cmpNum = (a: number | null | undefined, b: number | null | undefined, desc: boolean) => {
      const av = a != null && Number.isFinite(a) ? a : null;
      const bv = b != null && Number.isFinite(b) ? b : null;
      if (av === null && bv === null) return 0;
      if (av === null) return 1;
      if (bv === null) return -1;
      return desc ? bv - av : av - bv;
    };
    return [...filtered].sort((a, b) => {
      if (stSortKey === "symbol") {
        const c = a.symbol.localeCompare(b.symbol);
        return stSortDesc ? -c : c;
      }
      if (stSortKey === "price") return cmpNum(a.last_price, b.last_price, stSortDesc);
      if (stSortKey === "d1") return cmpNum(a.day_change_pct, b.day_change_pct, stSortDesc);
      if (stSortKey === "d5") return cmpNum(a.ret_5d_pct, b.ret_5d_pct, stSortDesc);
      if (stSortKey === "rs") return cmpNum(a.mansfield_rs_pct, b.mansfield_rs_pct, stSortDesc);
      if (stSortKey === "deliv") return cmpNum(a.deliv_zscore, b.deliv_zscore, stSortDesc);
      return cmpNum(a.up_score, b.up_score, stSortDesc);
    });
  }, [drillSector, stockFilter, stockSearch, stSortKey, stSortDesc]);

  if (loading && !overview) {
    return (
      <div className="p-6 max-w-[1440px] mx-auto">
        <div className="py-20 text-center space-y-2">
          <Loader2 className="h-8 w-8 animate-spin mx-auto text-primary" />
          <p className="text-sm text-muted-foreground">
            Scanning 15 NSE Sectors (619 stocks) for RRG rotation, breadth &amp; delivery accumulation...
          </p>
        </div>
      </div>
    );
  }

  if (!overview && overviewError) {
    return (
      <div className="p-6 max-w-[1440px] mx-auto">
        <Card className="border-rose-500/40 bg-rose-500/[0.04]">
          <CardContent className="py-12 text-center space-y-3">
            <AlertTriangle className="h-7 w-7 text-rose-500 mx-auto" />
            <div className="text-sm font-semibold">Failed to load Sector Radar</div>
            <p className="text-xs text-muted-foreground max-w-md mx-auto">{overviewError}</p>
            <Button size="sm" onClick={() => void loadOverview(false)} className="gap-1.5">
              <RefreshCw className="h-3.5 w-3.5" />
              Retry
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  const buckets = overview?.summary_buckets;
  // Also fallback to overview's selected sector summary while drilldown loads so switching feels instant
  const activeSectorSummary =
    drillSector || overview?.sectors.find((s) => s.slug === selectedSlug) || overview?.sectors[0] || null;

  return (
    <div className="p-3 sm:p-5 space-y-3 max-w-[1480px] mx-auto">
      {/* Compact Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
          <h1 className="text-lg sm:text-xl font-bold tracking-tight flex items-center gap-2">
            <Radar className="h-5 w-5 text-primary" />
            Sector Radar
          </h1>
          <span className="text-xs text-muted-foreground">
            NIFTY 20D {overview?.nifty_ret_20d ?? 0}% · Click any sector to inspect stocks going up or falling side-by-side
          </span>
        </div>

        <div className="flex items-center gap-2">
          {overview?.generated_at_ist && (
            <Badge variant="outline" className="text-[11px] font-mono">
              {overview.generated_at_ist}
            </Badge>
          )}
          <Button
            size="sm"
            variant="outline"
            className="h-7 text-xs gap-1"
            onClick={() => void loadOverview(true)}
            disabled={refreshing}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        </div>
      </div>

      {overview && overviewError && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
          <span className="flex items-center gap-1.5">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            {overviewError} (showing last loaded snapshot)
          </span>
          <Button size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void loadOverview(true)}>
            Retry
          </Button>
        </div>
      )}

      {/* Compact Horizontal Horizon Filter + Clickable Sector Strip */}
      <Card>
        <CardContent className="p-2.5 space-y-2">
          {/* Row 1: Horizontal Horizon Filter Tabs */}
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                {
                  key: "ALL",
                  label: `All Sectors (${overview?.sectors_count || 0})`,
                  icon: null,
                  activeCls: "",
                },
                {
                  key: "TODAY",
                  label: `Growing Today (${buckets?.today.length || 0})`,
                  icon: <Flame className="h-3 w-3 text-emerald-500" />,
                  activeCls: "bg-emerald-600 hover:bg-emerald-700 text-white",
                },
                {
                  key: "TOMORROW",
                  label: `Early Turn: 1–2D (${buckets?.tomorrow.length || 0})`,
                  icon: <Compass className="h-3 w-3 text-sky-500" />,
                  activeCls: "bg-sky-600 hover:bg-sky-700 text-white",
                },
                {
                  key: "FEW_DAYS",
                  label: `3–10D Swing (${buckets?.few_days.length || 0})`,
                  icon: <TrendingUp className="h-3 w-3 text-primary" />,
                  activeCls: "",
                },
                {
                  key: "AVOID",
                  label: `Weak / Cooling (${buckets?.avoid.length || 0})`,
                  icon: <AlertTriangle className="h-3 w-3 text-rose-500" />,
                  activeCls: "bg-rose-600 hover:bg-rose-700 text-white",
                },
              ] as const
            ).map((h) => (
              <Button
                key={h.key}
                type="button"
                size="sm"
                variant={horizonFilter === h.key ? "default" : "outline"}
                className={`h-7 px-2.5 text-xs gap-1.5 ${horizonFilter === h.key ? h.activeCls : ""}`}
                onClick={() => handleHorizonChange(h.key)}
              >
                {horizonFilter !== h.key && h.icon}
                {h.label}
              </Button>
            ))}
          </div>

          {/* Row 2: Horizontal Scrollable / Wrapping Sector Pills */}
          <div className="flex flex-wrap gap-1.5 pt-1 border-t">
            {visibleSectors.length === 0 ? (
              <span className="text-xs text-muted-foreground py-0.5">No sectors match this timing filter right now.</span>
            ) : (
              visibleSectors.map((sec) => {
                const isSel = sec.slug === selectedSlug;
                return (
                  <button
                    key={sec.slug}
                    type="button"
                    onClick={() => handleSelectSector(sec.slug)}
                    onMouseEnter={() => setHoveredSlug(sec.slug)}
                    onMouseLeave={() => setHoveredSlug(null)}
                    className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs transition cursor-pointer ${
                      isSel
                        ? "border-primary bg-primary/15 ring-1 ring-primary font-semibold"
                        : "hover:bg-muted/60 bg-background"
                    }`}
                  >
                    <span>{sec.short_name}</span>
                    <span className="font-mono text-[10px] px-1 rounded bg-muted">{sec.potential_score}</span>
                    <span className={`font-mono text-[11px] ${pnlClass(sec.ret_1d_pct)}`}>
                      {sec.ret_1d_pct >= 0 ? "+" : ""}{sec.ret_1d_pct.toFixed(1)}%
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </CardContent>
      </Card>

      {/* Main Side-by-Side Split: LEFT = RRG / Table | RIGHT = Selected Sector UP vs DOWN Stocks */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
        {/* LEFT PANEL */}
        <Card className="xl:col-span-5">
          <CardHeader className="py-2.5 pb-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="text-sm">
                {leftView === "RRG" ? "Rotation Map (RRG vs NIFTY 50)" : "Sector Comparison Table"}
              </CardTitle>
              <div className="flex items-center gap-1">
                <Button
                  type="button"
                  size="sm"
                  variant={leftView === "RRG" ? "default" : "outline"}
                  className="h-6 px-2 text-[11px]"
                  onClick={() => setLeftView("RRG")}
                >
                  RRG Map
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={leftView === "TABLE" ? "default" : "outline"}
                  className="h-6 px-2 text-[11px]"
                  onClick={() => setLeftView("TABLE")}
                >
                  Table ({visibleSectors.length})
                </Button>
              </div>
            </div>
          </CardHeader>
          <CardContent className="pt-0">
            {leftView === "RRG" ? (
              <RRGChart
                sectors={visibleSectors}
                drillSector={activeSectorSummary}
                selectedSlug={selectedSlug}
                hoveredSlug={hoveredSlug}
                onSelectSector={handleSelectSector}
                onHoverSlug={setHoveredSlug}
              />
            ) : (
              <div className="max-h-[540px] overflow-auto rounded-md border">
                <Table className="min-w-[420px]">
                  <TableHeader className="sticky top-0 z-10 bg-card">
                    <TableRow>
                      <TableHead className="text-xs cursor-pointer select-none" onClick={() => toggleSecSort("name")}>
                        Sector{secSortKey === "name" ? (secSortDesc ? " ↓" : " ↑") : ""}
                      </TableHead>
                      <TableHead className="text-xs">Quad</TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleSecSort("score")}>
                        Score{secSortKey === "score" ? (secSortDesc ? " ↓" : " ↑") : ""}
                      </TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleSecSort("d1")}>
                        1D{secSortKey === "d1" ? (secSortDesc ? " ↓" : " ↑") : ""}
                      </TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleSecSort("d5")}>
                        5D{secSortKey === "d5" ? (secSortDesc ? " ↓" : " ↑") : ""}
                      </TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleSecSort("b20")}>
                        &gt;20D{secSortKey === "b20" ? (secSortDesc ? " ↓" : " ↑") : ""}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {sortedVisibleSectors.length === 0 ? (
                      <TableRow>
                        <TableCell colSpan={6} className="text-center py-6 text-xs text-muted-foreground">
                          No sectors match this timing filter.
                        </TableCell>
                      </TableRow>
                    ) : sortedVisibleSectors.map((sec) => {
                      const isSel = sec.slug === selectedSlug;
                      return (
                        <TableRow
                          key={sec.slug}
                          onClick={() => handleSelectSector(sec.slug)}
                          onMouseEnter={() => setHoveredSlug(sec.slug)}
                          onMouseLeave={() => setHoveredSlug(null)}
                          className={`cursor-pointer ${isSel ? "bg-primary/10" : ""}`}
                        >
                          <TableCell className="text-xs font-semibold">{sec.short_name}</TableCell>
                          <TableCell className="text-xs">
                            <Badge className={`text-[10px] ${quadrantBadgeClass(sec.quadrant)}`}>{sec.quadrant.slice(0, 4)}</Badge>
                          </TableCell>
                          <TableCell className="text-xs text-right font-mono font-bold tabular-nums">{sec.potential_score}</TableCell>
                          <TableCell className={`text-xs text-right font-mono tabular-nums ${pnlClass(sec.ret_1d_pct)}`}>
                            {Number.isFinite(sec.ret_1d_pct) ? `${sec.ret_1d_pct >= 0 ? "+" : ""}${sec.ret_1d_pct.toFixed(1)}%` : "—"}
                          </TableCell>
                          <TableCell className={`text-xs text-right font-mono tabular-nums ${pnlClass(sec.ret_5d_pct)}`}>
                            {Number.isFinite(sec.ret_5d_pct) ? `${sec.ret_5d_pct >= 0 ? "+" : ""}${sec.ret_5d_pct.toFixed(1)}%` : "—"}
                          </TableCell>
                          <TableCell className="text-xs text-right font-mono tabular-nums">
                            {Number.isFinite(sec.pct_above_20dma) ? `${sec.pct_above_20dma.toFixed(0)}%` : "—"}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>

        {/* RIGHT PANEL: Selected Sector Stocks RIGHT SIDE-BY-SIDE */}
        {activeSectorSummary && (
          <Card className="xl:col-span-7">
            <CardHeader className="py-2.5 pb-2 border-b">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <CardTitle className="text-base">{activeSectorSummary.name}</CardTitle>
                    <Badge className={`text-[10px] ${quadrantBadgeClass(activeSectorSummary.quadrant)}`}>
                      {activeSectorSummary.quadrant}
                    </Badge>
                    <Badge variant="outline" className="font-mono text-[10px]">
                      Score {activeSectorSummary.potential_score} · {activeSectorSummary.horizon_label}
                    </Badge>
                    {drillLoading && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />}
                  </div>
                  <p className="text-[11px] text-muted-foreground mt-0.5 font-mono">
                    &gt;20DMA {activeSectorSummary.pct_above_20dma}% · &gt;50DMA {activeSectorSummary.pct_above_50dma}% · Adv/Dec {activeSectorSummary.adv_count}/{activeSectorSummary.dec_count} · Deliv {activeSectorSummary.avg_deliv_zscore >= 0 ? "+" : ""}{activeSectorSummary.avg_deliv_zscore}σ · RS vs NIFTY {activeSectorSummary.rs_vs_nifty_20d >= 0 ? "+" : ""}{activeSectorSummary.rs_vs_nifty_20d}%
                  </p>
                </div>

                <div className="flex items-center gap-1">
                  <Button
                    type="button"
                    size="sm"
                    variant={rightTab === "PICKS" ? "default" : "outline"}
                    className="h-7 px-2.5 text-xs"
                    onClick={() => setRightTab("PICKS")}
                  >
                    Up vs Down Picks
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant={rightTab === "ALL_STOCKS" ? "default" : "outline"}
                    className="h-7 px-2.5 text-xs"
                    onClick={() => setRightTab("ALL_STOCKS")}
                  >
                    All ({activeSectorSummary.stocks?.length ?? activeSectorSummary.stocks_count})
                  </Button>
                </div>
              </div>
            </CardHeader>

            <CardContent className="p-3">
              {rightTab === "PICKS" ? (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {/* Likely to Go Up */}
                  <div className="space-y-2">
                    <div className="text-xs font-semibold text-emerald-700 dark:text-emerald-300 flex items-center gap-1.5 pb-1 border-b border-emerald-500/25">
                      <TrendingUp className="h-3.5 w-3.5" />
                      Expected to Go Up
                    </div>
                    {activeSectorSummary.top_up_stocks.slice(0, 7).map((st) => (
                      <Link
                        key={`up-${st.symbol}`}
                        href={`/technicals?symbol=${encodeURIComponent(st.symbol)}`}
                        className="block rounded-md border border-emerald-500/20 p-2 hover:bg-muted/50 transition"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span className="font-mono font-bold text-xs">{st.symbol}</span>
                            <Badge className={`text-[10px] truncate ${outlookBadgeClass(st.outlook)}`}>
                              {st.setup_type}
                            </Badge>
                          </div>
                          <div className="flex items-center gap-2 text-[11px] font-mono shrink-0">
                            <span>₹{st.last_price.toFixed(1)}</span>
                            <span className={pnlClass(st.day_change_pct)}>
                              {st.day_change_pct >= 0 ? "+" : ""}{st.day_change_pct.toFixed(1)}%
                            </span>
                            <span className="font-bold text-emerald-600 dark:text-emerald-400">{st.up_score}</span>
                            <ArrowUpRight className="h-3 w-3 text-muted-foreground" />
                          </div>
                        </div>
                        <p className="text-[11px] text-muted-foreground mt-0.5 truncate" title={st.reason}>
                          {st.reason}
                        </p>
                      </Link>
                    ))}
                  </div>

                  {/* Likely to Fall / Weak */}
                  <div className="space-y-2">
                    <div className="text-xs font-semibold text-rose-700 dark:text-rose-300 flex items-center gap-1.5 pb-1 border-b border-rose-500/25">
                      <TrendingDown className="h-3.5 w-3.5" />
                      Expected to Fall / Stay Weak
                    </div>
                    {activeSectorSummary.top_down_stocks.slice(0, 7).map((st) => (
                      <Link
                        key={`dn-${st.symbol}`}
                        href={`/technicals?symbol=${encodeURIComponent(st.symbol)}`}
                        className="block rounded-md border border-rose-500/20 p-2 hover:bg-muted/50 transition"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span className="font-mono font-bold text-xs">{st.symbol}</span>
                            <Badge className={`text-[10px] ${outlookBadgeClass("RISK_DOWN")}`}>
                              Risk {st.down_score}
                            </Badge>
                          </div>
                          <div className="flex items-center gap-2 text-[11px] font-mono shrink-0">
                            <span>₹{st.last_price.toFixed(1)}</span>
                            <span className={pnlClass(st.ret_5d_pct)}>
                              5D {st.ret_5d_pct >= 0 ? "+" : ""}{st.ret_5d_pct.toFixed(1)}%
                            </span>
                            <ArrowUpRight className="h-3 w-3 text-muted-foreground" />
                          </div>
                        </div>
                        <p className="text-[11px] text-muted-foreground mt-0.5 truncate" title={st.reason}>
                          {st.reason || `RSI ${st.rsi_14} · Mansfield RS ${st.mansfield_rs_pct ?? 0}%`}
                        </p>
                      </Link>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1">
                      {(["ALL", "UP", "DOWN"] as const).map((f) => (
                        <Button
                          key={f}
                          type="button"
                          size="sm"
                          variant={stockFilter === f ? "default" : "outline"}
                          className="h-6 px-2 text-[11px]"
                          onClick={() => setStockFilter(f)}
                        >
                          {f === "ALL" ? "All" : f === "UP" ? "Likely Up" : "Likely Fall"}
                        </Button>
                      ))}
                    </div>
                    <div className="relative">
                      <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2 top-1/2 -translate-y-1/2" />
                      <Input
                        value={stockSearch}
                        onChange={(e) => setStockSearch(e.target.value)}
                        placeholder="Search stock..."
                        className="h-8 pl-7 text-xs w-40"
                      />
                    </div>
                  </div>
                  <div className="max-h-[470px] overflow-auto rounded-md border">
                    <Table className="min-w-[560px]">
                      <TableHeader className="sticky top-0 z-10 bg-card">
                        <TableRow>
                          <TableHead className="text-xs cursor-pointer select-none" onClick={() => toggleStSort("symbol")}>
                            Symbol{stSortKey === "symbol" ? (stSortDesc ? " ↓" : " ↑") : ""}
                          </TableHead>
                          <TableHead className="text-xs">Setup</TableHead>
                          <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleStSort("price")}>
                            LTP{stSortKey === "price" ? (stSortDesc ? " ↓" : " ↑") : ""}
                          </TableHead>
                          <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleStSort("d1")}>
                            1D{stSortKey === "d1" ? (stSortDesc ? " ↓" : " ↑") : ""}
                          </TableHead>
                          <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleStSort("d5")}>
                            5D{stSortKey === "d5" ? (stSortDesc ? " ↓" : " ↑") : ""}
                          </TableHead>
                          <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleStSort("rs")}>
                            RS{stSortKey === "rs" ? (stSortDesc ? " ↓" : " ↑") : ""}
                          </TableHead>
                          <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleStSort("deliv")}>
                            Deliv Z{stSortKey === "deliv" ? (stSortDesc ? " ↓" : " ↑") : ""}
                          </TableHead>
                          <TableHead className="text-xs text-right cursor-pointer select-none" onClick={() => toggleStSort("up")}>
                            Up/Dn{stSortKey === "up" ? (stSortDesc ? " ↓" : " ↑") : ""}
                          </TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {activeStocks.length === 0 ? (
                          <TableRow>
                            <TableCell colSpan={8} className="text-center py-6 text-xs text-muted-foreground">
                              No stocks match the current filter.
                            </TableCell>
                          </TableRow>
                        ) : activeStocks.map((st) => (
                          <TableRow key={st.symbol}>
                            <TableCell className="text-xs font-mono font-semibold">
                              <Link href={`/technicals?symbol=${encodeURIComponent(st.symbol)}`} className="hover:underline">
                                {st.symbol}
                              </Link>
                            </TableCell>
                            <TableCell className="text-xs">
                              <Badge className={`text-[10px] ${outlookBadgeClass(st.outlook)}`}>{st.setup_type}</Badge>
                            </TableCell>
                            <TableCell className="text-xs text-right font-mono tabular-nums">
                              {Number.isFinite(st.last_price) ? `₹${st.last_price.toFixed(1)}` : "—"}
                            </TableCell>
                            <TableCell className={`text-xs text-right font-mono tabular-nums ${pnlClass(st.day_change_pct)}`}>
                              {Number.isFinite(st.day_change_pct) ? `${st.day_change_pct >= 0 ? "+" : ""}${st.day_change_pct.toFixed(1)}%` : "—"}
                            </TableCell>
                            <TableCell className={`text-xs text-right font-mono tabular-nums ${pnlClass(st.ret_5d_pct)}`}>
                              {Number.isFinite(st.ret_5d_pct) ? `${st.ret_5d_pct >= 0 ? "+" : ""}${st.ret_5d_pct.toFixed(1)}%` : "—"}
                            </TableCell>
                            <TableCell className={`text-xs text-right font-mono tabular-nums ${pnlClass(st.mansfield_rs_pct)}`}>
                              {st.mansfield_rs_pct != null && Number.isFinite(st.mansfield_rs_pct) ? `${st.mansfield_rs_pct >= 0 ? "+" : ""}${st.mansfield_rs_pct}%` : "—"}
                            </TableCell>
                            <TableCell className="text-xs text-right font-mono tabular-nums">
                              {st.deliv_zscore != null && Number.isFinite(st.deliv_zscore) ? `${st.deliv_zscore >= 0 ? "+" : ""}${st.deliv_zscore}σ` : "—"}
                            </TableCell>
                            <TableCell className="text-xs text-right font-mono tabular-nums whitespace-nowrap">
                              <span className="text-emerald-600 dark:text-emerald-400 font-semibold">{st.up_score}</span>/
                              <span className="text-rose-600 dark:text-rose-400">{st.down_score}</span>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  );
}

export function SectorRadarView() {
  return (
    <Suspense
      fallback={
        <div className="p-6 text-sm text-muted-foreground flex items-center gap-2">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading Sector Radar...
        </div>
      }
    >
      <SectorRadarContent />
    </Suspense>
  );
}
