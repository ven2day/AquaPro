"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  getAnalysisHistory,
  getAutoScannerStatus,
  getCalendarUpcoming,
  getConcentrationSummary,
  getCurrentRegime,
  getDailyVerdict,
  getFiiDiiBias,
  getMarketStatus,
  getPaperTradingStats,
  getPositions,
  getRecommendations,
  getSectorRadar,
  getSupportResistanceScan,
  getWatchlist,
  openPaperTrade,
} from "@/lib/api";
import type { AnalysisHistoryItem } from "@/lib/types";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { TickerSearch } from "@/components/TickerSearch";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { KpiRibbon } from "@/components/terminal/KpiRibbon";
import { AlphaBlotter } from "@/components/terminal/AlphaBlotter";
import { SectorMatrixPanel } from "@/components/terminal/SectorMatrixPanel";
import { PortfolioRiskPanel } from "@/components/terminal/PortfolioRiskPanel";
import { DeskOpsRail } from "@/components/terminal/DeskOpsRail";
import type {
  MarketStatus,
  SelectedSymbolMeta,
  TerminalAutoScanStatus,
  TerminalBottomItem,
  TerminalCalendarPayload,
  TerminalConcentration,
  TerminalFiiDii,
  TerminalPaperStats,
  TerminalPositionsPayload,
  TerminalRecommendations,
  TerminalRegime,
  TerminalSectorRadar,
  TerminalVerdict,
  WatchlistItem,
} from "@/components/terminal/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  Activity,
  Calculator,
  Clock,
  FlaskConical,
  Radar,
  RefreshCw,
} from "lucide-react";

const InteractiveStockChart = dynamic(
  () => import("@/components/charts/InteractiveStockChart").then((m) => m.InteractiveStockChart),
  { ssr: false, loading: () => <div className="h-[410px] animate-pulse rounded bg-muted/30" /> },
);

export function DeepTerminalView() {
  const router = useRouter();
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "unified";
  const liveMode = workflow.liveMode;

  const [jumpTicker, setJumpTicker] = useState("");
  const [calcOpen, setCalcOpen] = useState(false);
  const [selectedMeta, setSelectedMeta] = useState<SelectedSymbolMeta | null>(null);
  const [trackingPaper, setTrackingPaper] = useState(false);
  const [refreshingAll, setRefreshingAll] = useState(false);

  // Independent parallel telemetry state
  const [marketStatus, setMarketStatus] = useState<MarketStatus | null>(null);
  const [verdict, setVerdict] = useState<TerminalVerdict | null>(null);
  const [regime, setRegime] = useState<TerminalRegime | null>(null);
  const [fiiDii, setFiiDii] = useState<TerminalFiiDii | null>(null);
  const [recs, setRecs] = useState<TerminalRecommendations | null>(null);
  const [bottoms, setBottoms] = useState<TerminalBottomItem[]>([]);
  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([]);
  const [positions, setPositions] = useState<TerminalPositionsPayload | null>(null);
  const [concentration, setConcentration] = useState<TerminalConcentration | null>(null);
  const [sectorRadar, setSectorRadar] = useState<TerminalSectorRadar | null>(null);
  const [calendar, setCalendar] = useState<TerminalCalendarPayload | null>(null);
  const [autoScan, setAutoScan] = useState<TerminalAutoScanStatus | null>(null);
  const [paperStats, setPaperStats] = useState<TerminalPaperStats | null>(null);
  const [analyses, setAnalyses] = useState<AnalysisHistoryItem[]>([]);

  const [loadingRecs, setLoadingRecs] = useState(true);
  const [loadingBottoms, setLoadingBottoms] = useState(true);
  const [loadingWatch, setLoadingWatch] = useState(true);
  const [loadingRadar, setLoadingRadar] = useState(true);
  const [loadingPortfolio, setLoadingPortfolio] = useState(true);

  const loadUniverseFeeds = useCallback(
    async (opts?: { forceRefresh?: boolean }) => {
      const fr = Boolean(opts?.forceRefresh);
      if (!recs) setLoadingRecs(true);
      if (bottoms.length === 0) setLoadingBottoms(true);

      void getDailyVerdict(universe)
        .then((d) => setVerdict(d as TerminalVerdict))
        .catch(() => {});

      void getRecommendations(universe, 2, fr, "1d", true, undefined, liveMode)
        .then((d) => {
          const payload = d as TerminalRecommendations;
          setRecs(payload);
          const first = payload.strong_buys?.[0] || payload.buys?.[0];
          if (first) {
            setSelectedMeta((prev) =>
              prev && prev.ticker !== first.ticker
                ? prev
                : {
                    ticker: first.ticker,
                    price: first.price,
                    changePct: first.change_pct,
                    rsi: first.rsi,
                    sector: first.sector,
                    direction: first.direction,
                    score: first.score,
                    tradePlan: first.trade_plan
                      ? {
                          entry: first.trade_plan.entry_limit ?? first.price,
                          stopLoss: first.trade_plan.stop_loss,
                          target1: first.trade_plan.target_1,
                          target2: first.trade_plan.target_2,
                          rrRatio: first.trade_plan.rr_ratio,
                        }
                      : undefined,
                    supportResistance:
                      first.near_support || first.near_resistance
                        ? {
                            support: first.near_support ?? undefined,
                            resistance: first.near_resistance ?? undefined,
                          }
                        : undefined,
                    orderBlock: first.order_block ?? null,
                    flow: first.flow_confluence ?? null,
                    swing: first.swing_forecast ?? null,
                  },
            );
          }
        })
        .catch(() => {})
        .finally(() => setLoadingRecs(false));

      void getSupportResistanceScan({
        universe,
        period: "2y",
        verdict: "BOTTOM_BUY",
        sort_by: "bottom_score",
        order: "desc",
        force_refresh: fr,
      })
        .then((d) => {
          const res = d as { items?: TerminalBottomItem[] };
          setBottoms((res.items || []).slice(0, 40));
        })
        .catch(() => {})
        .finally(() => setLoadingBottoms(false));

      void getAutoScannerStatus(universe)
        .then((d) => setAutoScan(d as TerminalAutoScanStatus))
        .catch(() => {});
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [universe, liveMode],
  );

  const loadMarketAndDesk = useCallback(async (forceRefresh = false) => {
    void getMarketStatus(forceRefresh)
      .then((d) => setMarketStatus(d as MarketStatus))
      .catch(() => {});
    void getCurrentRegime()
      .then((d) => setRegime(d as TerminalRegime))
      .catch(() => {});
    void getFiiDiiBias()
      .then((d) => setFiiDii(d as TerminalFiiDii))
      .catch(() => {});
    void getPositions()
      .then((d) => setPositions(d as TerminalPositionsPayload))
      .catch(() => {})
      .finally(() => setLoadingPortfolio(false));
    void getConcentrationSummary()
      .then((d) => setConcentration(d as TerminalConcentration))
      .catch(() => {});
    void getSectorRadar(forceRefresh)
      .then((d) => setSectorRadar(d as TerminalSectorRadar))
      .catch(() => {})
      .finally(() => setLoadingRadar(false));
    void getCalendarUpcoming(14)
      .then((d) => setCalendar(d as TerminalCalendarPayload))
      .catch(() => {});
    void getPaperTradingStats()
      .then((d) => setPaperStats(d as TerminalPaperStats))
      .catch(() => {});
    void getAnalysisHistory(5)
      .then((d) => setAnalyses(Array.isArray(d) ? (d as AnalysisHistoryItem[]) : []))
      .catch(() => {});
  }, []);

  const loadWatchlist = useCallback(async (live = false) => {
    void getWatchlist(live)
      .then((d) => setWatchlist(Array.isArray(d) ? (d as WatchlistItem[]) : []))
      .catch(() => {})
      .finally(() => setLoadingWatch(false));
  }, []);

  useEffect(() => {
    void loadMarketAndDesk(false);
    void loadWatchlist(false);
  }, [loadMarketAndDesk, loadWatchlist]);

  useEffect(() => {
    void loadUniverseFeeds({ forceRefresh: false });
  }, [loadUniverseFeeds]);

  useEffect(() => {
    const onRefreshed = () => {
      void loadMarketAndDesk(false);
      void loadUniverseFeeds({ forceRefresh: false });
      void loadWatchlist(false);
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [loadMarketAndDesk, loadUniverseFeeds, loadWatchlist]);

  const isLiveSession =
    marketStatus?.session === "open" ||
    marketStatus?.session === "pre_market" ||
    marketStatus?.session === "closing_hour";
  useVisibleInterval(() => {
    void getMarketStatus(isLiveSession)
      .then((d) => setMarketStatus(d as MarketStatus))
      .catch(() => {});
    if (isLiveSession) {
      void loadMarketAndDesk(false);
      void loadUniverseFeeds({ forceRefresh: false });
      void loadWatchlist(false);
    }
  }, isLiveSession ? 15_000 : 60_000);

  const handleSelectTickerByName = useCallback(
    (ticker: string) => {
      const clean = ticker.trim().toUpperCase();
      if (!clean) return;
      const fromRec = [
        ...(recs?.strong_buys || []),
        ...(recs?.buys || []),
        ...(recs?.strong_sells || []),
        ...(recs?.sells || []),
      ].find((p) => p.ticker.toUpperCase() === clean);
      if (fromRec) {
        setSelectedMeta({
          ticker: fromRec.ticker,
          price: fromRec.price,
          changePct: fromRec.change_pct,
          rsi: fromRec.rsi,
          sector: fromRec.sector,
          direction: fromRec.direction,
          score: fromRec.score,
          tradePlan: fromRec.trade_plan
            ? {
                entry: fromRec.trade_plan.entry_limit ?? fromRec.price,
                stopLoss: fromRec.trade_plan.stop_loss,
                target1: fromRec.trade_plan.target_1,
                target2: fromRec.trade_plan.target_2,
                rrRatio: fromRec.trade_plan.rr_ratio,
              }
            : undefined,
          supportResistance:
            fromRec.near_support || fromRec.near_resistance
              ? {
                  support: fromRec.near_support ?? undefined,
                  resistance: fromRec.near_resistance ?? undefined,
                }
              : undefined,
          orderBlock: fromRec.order_block ?? null,
          flow: fromRec.flow_confluence ?? null,
          swing: fromRec.swing_forecast ?? null,
        });
        return;
      }
      const fromBottom = bottoms.find((b) => b.ticker.toUpperCase() === clean);
      if (fromBottom) {
        setSelectedMeta({
          ticker: fromBottom.ticker,
          price: fromBottom.price,
          changePct: fromBottom.chg_pct,
          rsi: fromBottom.metrics?.rsi14 ?? null,
          sector: fromBottom.sector,
          direction: "BOTTOM BUY",
          score: fromBottom.bottom_score,
          tradePlan: {
            entry: fromBottom.price,
            stopLoss: fromBottom.trade_plan?.stop_loss,
            target1: fromBottom.trade_plan?.target_1,
            target2: fromBottom.trade_plan?.target_2,
            rrRatio: fromBottom.trade_plan?.rr_ratio,
          },
          supportResistance: {
            support: fromBottom.bottom_support ?? fromBottom.support_s1 ?? undefined,
            resistance: fromBottom.resistance_r1 ?? undefined,
          },
        });
        return;
      }
      setSelectedMeta({ ticker: clean });
    },
    [recs, bottoms],
  );

  const activeSymbol = (selectedMeta?.ticker || "RELIANCE").toUpperCase();
  const quickChips = useMemo(() => {
    return [...(recs?.strong_buys || []), ...(recs?.buys || [])].slice(0, 5);
  }, [recs]);

  const handleTrackPaper = async () => {
    setTrackingPaper(true);
    try {
      const res = (await openPaperTrade({
        ticker: activeSymbol,
        source: "terminal_desk",
        strategy: `Terminal Desk (${selectedMeta?.direction || "BUY"})`,
        signal: selectedMeta?.direction?.includes("SELL") ? "SELL" : "BUY",
        timeframe: "1d",
        capital_inr: 50000,
        stop_loss: selectedMeta?.tradePlan?.stopLoss ?? undefined,
        target_1: selectedMeta?.tradePlan?.target1 ?? undefined,
        target_2: selectedMeta?.tradePlan?.target2 ?? undefined,
      })) as { ok?: boolean; error?: string; entry_price?: number; quantity?: number };
      if (res.ok === false) {
        toast.error(res.error || "Could not open paper trade");
      } else {
        toast.success(`Paper Order Filled: ${activeSymbol}`, {
          description: `${res.quantity ?? 1} sh @ ₹${res.entry_price} (₹50k allocation)`,
          action: { label: "Paper Desk", onClick: () => router.push("/simulation") },
        });
        void getPaperTradingStats().then((d) => setPaperStats(d as TerminalPaperStats));
      }
    } catch (e) {
      toast.error(errorMessage(e, "Failed to open paper trade"));
    } finally {
      setTrackingPaper(false);
    }
  };

  const handleGlobalRefresh = async () => {
    setRefreshingAll(true);
    await Promise.allSettled([
      loadMarketAndDesk(true),
      loadUniverseFeeds({ forceRefresh: true }),
      loadWatchlist(true),
    ]);
    setRefreshingAll(false);
  };

  const tp = selectedMeta?.tradePlan;
  const chg = selectedMeta?.changePct;
  const nifty = marketStatus?.nifty;
  const banknifty = marketStatus?.banknifty;

  return (
    <div className="p-2.5 sm:p-3.5 max-w-[1720px] mx-auto space-y-2.5">
      {/* Row 1: Compact Institutional Market Tape + Command Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-1.5 rounded-lg border border-border/80 bg-card/95">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-xs tabular-nums">
          <div className="inline-flex items-center gap-1.5">
            <span
              className={`h-2 w-2 rounded-full ${
                isLiveSession ? "bg-emerald-500 animate-pulse" : "bg-rose-500/80"
              }`}
            />
            <span className="text-[11px] font-bold uppercase tracking-wider text-foreground">
              {marketStatus?.session ? marketStatus.session.replace("_", " ") : "LOADING"}
            </span>
            {nifty?.latest_bar && (
              <span className="text-[10px] text-muted-foreground hidden sm:inline">
                {nifty.latest_bar}
              </span>
            )}
          </div>

          <span className="h-3.5 w-px bg-border hidden sm:inline-block" />

          {nifty ? (
            <div className="flex items-center gap-1.5">
              <span className="text-[10px] text-muted-foreground">NIFTY 50</span>
              <span className="font-bold text-foreground">
                {nifty.price.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
              </span>
              <span className={`text-[11px] font-semibold ${nifty.change_percent >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                {nifty.change_percent >= 0 ? "+" : ""}{nifty.change_percent.toFixed(2)}%
              </span>
            </div>
          ) : (
            <div className="h-4 w-36 rounded bg-muted/40 animate-pulse" />
          )}

          {banknifty ? (
            <div className="hidden md:flex items-center gap-1.5">
              <span className="text-[10px] text-muted-foreground">BANKNIFTY</span>
              <span className="font-bold text-foreground">
                {banknifty.price.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
              </span>
              <span className={`text-[11px] font-semibold ${banknifty.change_percent >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                {banknifty.change_percent >= 0 ? "+" : ""}{banknifty.change_percent.toFixed(2)}%
              </span>
            </div>
          ) : null}

          {marketStatus?.data_refreshed_at_ist && (
            <span className="hidden xl:inline-flex items-center gap-1 text-[10px] text-muted-foreground">
              <Clock className="h-3 w-3" /> {marketStatus.data_refreshed_at_ist.slice(11, 19)} IST
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 flex-wrap">
          <div className="w-40 sm:w-48">
            <TickerSearch
              value={jumpTicker}
              onChange={(v) => {
                const up = v.toUpperCase();
                setJumpTicker(up);
                if (up.length >= 2) handleSelectTickerByName(up);
              }}
              placeholder="Symbol jump..."
              className="h-7 text-[11px] font-mono bg-background/60"
            />
          </div>
          <Button
            type="button"
            size="sm"
            className="h-7 px-2.5 text-[11px] gap-1 font-mono"
            onClick={() => router.push(`/predictor?symbol=${encodeURIComponent(jumpTicker.trim() || activeSymbol)}`)}
          >
            <Radar className="h-3 w-3" /> Predict
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-7 px-2 text-[11px] gap-1 font-mono"
            onClick={() => router.push(`/predictor?symbol=${encodeURIComponent(jumpTicker.trim() || activeSymbol)}&tab=debate`)}
          >
            <Activity className="h-3 w-3 text-primary" /> Debate
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-7 px-2 text-[11px] gap-1 font-mono"
            onClick={() => setCalcOpen(true)}
            title="Position Size Calculator"
          >
            <Calculator className="h-3 w-3" />
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-7 w-7 p-0"
            disabled={refreshingAll}
            onClick={() => void handleGlobalRefresh()}
            title="Refresh terminal feeds"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshingAll ? "animate-spin" : ""}`} />
          </Button>
        </div>
      </div>

      {/* Row 2: 6-Cell Institutional KPI Ribbon */}
      <KpiRibbon
        marketStatus={marketStatus}
        verdict={verdict}
        regime={regime}
        fiiDii={fiiDii}
        recs={recs}
        positions={positions}
        concentration={concentration}
        paperStats={paperStats}
      />

      {/* Row 3: Primary Cockpit — Left 7 cols Terminal Chart + Execution Plan | Right 5 cols Alpha Blotter */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-2.5 items-stretch">
        <div className="xl:col-span-7 flex flex-col rounded-lg border border-border/80 bg-card/95 overflow-hidden min-w-0">
          {/* Chart Telemetry Header */}
          <div className="px-3 py-2 border-b border-border/70 bg-muted/25 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap font-mono tabular-nums min-w-0">
              <span className="text-sm font-bold tracking-tight text-foreground">{activeSymbol}</span>
              {selectedMeta?.price != null && (
                <span className="text-sm font-semibold text-foreground">
                  ₹{selectedMeta.price.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
                </span>
              )}
              {chg != null && (
                <span className={`text-xs font-semibold ${chg >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                  {chg >= 0 ? "+" : ""}{chg.toFixed(2)}%
                </span>
              )}
              {selectedMeta?.direction && (
                <Badge
                  variant="outline"
                  className={`text-[9px] px-1.5 py-0 ${
                    selectedMeta.direction.includes("SELL") || selectedMeta.direction === "AVOID_BEARISH"
                      ? "border-rose-500/45 text-rose-500 bg-rose-500/10"
                      : "border-emerald-500/45 text-emerald-500 bg-emerald-500/10"
                  }`}
                >
                  {selectedMeta.direction}
                </Badge>
              )}
              {selectedMeta?.rsi != null && (
                <span className="text-[10px] text-muted-foreground hidden sm:inline">
                  RSI <strong className="text-foreground">{selectedMeta.rsi.toFixed(0)}</strong>
                </span>
              )}
              {selectedMeta?.swing?.mansfield_rs_pct != null && (
                <span className="text-[10px] text-muted-foreground hidden md:inline">
                  RS <strong className={selectedMeta.swing.mansfield_rs_pct >= 0 ? "text-emerald-500" : "text-rose-500"}>
                    {selectedMeta.swing.mansfield_rs_pct >= 0 ? "+" : ""}{selectedMeta.swing.mansfield_rs_pct.toFixed(1)}%
                  </strong>
                </span>
              )}
              {selectedMeta?.flow?.label && (
                <Badge variant="outline" className="text-[9px] px-1.5 py-0 hidden lg:inline-flex">
                  Flow {selectedMeta.flow.label}
                </Badge>
              )}
              {selectedMeta?.swing?.hmm_state && (
                <span className="text-[10px] text-sky-400 hidden xl:inline">
                  {selectedMeta.swing.hmm_state}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1 shrink-0">
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={trackingPaper}
                onClick={() => void handleTrackPaper()}
                className="h-6 px-2 text-[10px] font-mono gap-1"
              >
                <FlaskConical className="h-3 w-3" /> Paper ₹50k
              </Button>
              <Link
                href={`/predictor?symbol=${encodeURIComponent(activeSymbol)}`}
                className="inline-flex items-center h-6 px-2 rounded border border-primary/40 bg-primary/10 text-[10px] font-mono font-semibold text-primary hover:bg-primary/20 transition-colors"
              >
                6-Model AI →
              </Link>
            </div>
          </div>

          {/* Quick Leader Chips */}
          {quickChips.length > 0 && (
            <div className="px-3 py-1 border-b border-border/50 flex items-center gap-1 overflow-x-auto bg-background/30">
              <span className="text-[9px] font-mono uppercase tracking-wider text-muted-foreground mr-1 shrink-0">
                Top:
              </span>
              {quickChips.map((q) => (
                <button
                  key={q.ticker}
                  type="button"
                  onClick={() => handleSelectTickerByName(q.ticker)}
                  className={`px-2 py-0.5 rounded text-[10px] font-mono whitespace-nowrap transition-colors ${
                    activeSymbol === q.ticker.toUpperCase()
                      ? "bg-primary/15 text-primary border border-primary/40 font-bold"
                      : "text-muted-foreground hover:text-foreground hover:bg-muted/40 border border-transparent"
                  }`}
                >
                  {q.ticker} <span className="opacity-70">{q.score >= 0 ? "+" : ""}{q.score.toFixed(1)}</span>
                </button>
              ))}
            </div>
          )}

          {/* Live TradingView Candlestick Chart with Trade Plan + S/R overlays */}
          <div className="flex-1 min-h-[406px]">
            <InteractiveStockChart
              symbol={activeSymbol}
              height={406}
              embedded
              tradePlanLines={
                tp
                  ? {
                      entry: tp.entry ?? undefined,
                      stopLoss: tp.stopLoss ?? undefined,
                      target1: tp.target1 ?? undefined,
                      target2: tp.target2 ?? undefined,
                    }
                  : undefined
              }
              supportResistance={selectedMeta?.supportResistance}
            />
          </div>

          {/* Execution Trade Plan Strip */}
          <div className="px-3 py-1.5 border-t border-border/70 bg-muted/20 grid grid-cols-3 sm:grid-cols-6 gap-2 text-[10px] font-mono tabular-nums">
            <div>
              <div className="text-muted-foreground uppercase">Entry</div>
              <div className="font-bold text-foreground">
                {tp?.entry != null ? `₹${tp.entry.toFixed(1)}` : "—"}
              </div>
            </div>
            <div>
              <div className="text-muted-foreground uppercase">Stop Loss</div>
              <div className="font-bold text-rose-500">
                {tp?.stopLoss != null ? `₹${tp.stopLoss.toFixed(1)}` : "—"}
              </div>
            </div>
            <div>
              <div className="text-muted-foreground uppercase">Target 1</div>
              <div className="font-bold text-emerald-500">
                {tp?.target1 != null ? `₹${tp.target1.toFixed(1)}` : "—"}
              </div>
            </div>
            <div className="hidden sm:block">
              <div className="text-muted-foreground uppercase">Target 2</div>
              <div className="font-bold text-emerald-400">
                {tp?.target2 != null ? `₹${tp.target2.toFixed(1)}` : "—"}
              </div>
            </div>
            <div className="hidden sm:block">
              <div className="text-muted-foreground uppercase">R : R</div>
              <div className="font-bold text-foreground">
                {tp?.rrRatio != null ? `1 : ${tp.rrRatio.toFixed(1)}` : "—"}
              </div>
            </div>
            <div className="hidden sm:block">
              <div className="text-muted-foreground uppercase">ML 10D</div>
              <div className={`font-bold ${selectedMeta?.swing?.prob_up_10d != null ? (selectedMeta.swing.prob_up_10d >= 55 ? "text-emerald-500" : selectedMeta.swing.prob_up_10d <= 45 ? "text-rose-500" : "text-foreground") : "text-muted-foreground"}`}>
                {selectedMeta?.swing?.prob_up_10d != null
                  ? `${selectedMeta.swing.prob_up_10d}% UP`
                  : selectedMeta?.orderBlock
                    ? `OB Q${selectedMeta.orderBlock.quality ?? ""}`
                    : "—"}
              </div>
            </div>
          </div>
        </div>

        <div className="xl:col-span-5 min-w-0">
          <AlphaBlotter
            recs={recs}
            bottoms={bottoms}
            watchlist={watchlist}
            loadingRecs={loadingRecs}
            loadingBottoms={loadingBottoms}
            loadingWatch={loadingWatch}
            activeTicker={activeSymbol}
            onSelectSymbol={(m) => setSelectedMeta(m)}
            onWatchlistChanged={() => void loadWatchlist(true)}
          />
        </div>
      </div>

      {/* Row 4: Lower Quantitative Intelligence Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-2.5">
        <div className="lg:col-span-5 min-w-0">
          <SectorMatrixPanel
            radar={sectorRadar}
            loading={loadingRadar}
            onSelectTicker={handleSelectTickerByName}
          />
        </div>
        <div className="lg:col-span-4 min-w-0">
          <PortfolioRiskPanel
            positions={positions}
            concentration={concentration}
            loading={loadingPortfolio}
            onSelectTicker={handleSelectTickerByName}
          />
        </div>
        <div className="lg:col-span-3 min-w-0">
          <DeskOpsRail
            autoScan={autoScan}
            calendar={calendar}
            analyses={analyses}
            onSelectTicker={handleSelectTickerByName}
            onScanCompleted={() => {
              void getAutoScannerStatus(universe).then((d) => setAutoScan(d as TerminalAutoScanStatus));
              void loadUniverseFeeds({ forceRefresh: false });
            }}
          />
        </div>
      </div>

      <PositionSizeCalculator open={calcOpen} onClose={() => setCalcOpen(false)} ticker={activeSymbol} />
    </div>
  );
}
