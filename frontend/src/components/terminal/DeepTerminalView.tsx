"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  getAnalysisHistory,
  getAutoScannerStatus,
  getCalendarUpcoming,
  getConcentrationSummary,
  getCurrentRegime,
  getDailyVerdict,
  getDecisionBoard,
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
import { DecisionSheetModal } from "@/components/decision/DecisionSheetModal";
import type { DecisionBoardPayload, DecisionItem } from "@/components/decision/DecisionVerdictBadge";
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
  ExternalLink,
  FlaskConical,
  Radar,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { cviewUrl } from "@/lib/cview";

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
  const [decisionBoard, setDecisionBoard] = useState<DecisionBoardPayload | null>(null);
  const [decisionSheetItem, setDecisionSheetItem] = useState<DecisionItem | null>(null);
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
  const [loadingDecision, setLoadingDecision] = useState(true);
  const [loadingBottoms, setLoadingBottoms] = useState(true);
  const [loadingWatch, setLoadingWatch] = useState(true);
  const [loadingRadar, setLoadingRadar] = useState(true);
  const [loadingPortfolio, setLoadingPortfolio] = useState(true);

  const loadUniverseFeeds = useCallback(
    async (opts?: { forceRefresh?: boolean }) => {
      const fr = Boolean(opts?.forceRefresh);
      if (!recs) setLoadingRecs(true);
      if (!decisionBoard) setLoadingDecision(true);
      if (bottoms.length === 0) setLoadingBottoms(true);

      void getDailyVerdict(universe)
        .then((d) => setVerdict(d as TerminalVerdict))
        .catch(() => {});

      void getDecisionBoard(universe, 50000, fr)
        .then((d) => {
          const payload = d as DecisionBoardPayload;
          setDecisionBoard(payload);
          const firstDesk = payload.buy_now?.[0] || payload.holdings_actions?.[0];
          if (firstDesk) {
            setSelectedMeta((prev) =>
              prev
                ? prev
                : {
                    ticker: firstDesk.ticker,
                    price: firstDesk.price,
                    changePct: firstDesk.change_pct,
                    sector: firstDesk.sector || null,
                    direction: firstDesk.holding ? `${firstDesk.holding.holding_action} · ${firstDesk.action_label}` : firstDesk.action_label,
                    score: firstDesk.conviction_pct,
                    tradePlan: {
                      entry: firstDesk.trade_plan?.entry ?? firstDesk.price,
                      stopLoss: firstDesk.trade_plan?.stop_loss ?? null,
                      target1: firstDesk.trade_plan?.target_1 ?? null,
                      target2: firstDesk.trade_plan?.target_2 ?? null,
                      rrRatio: firstDesk.trade_plan?.rr_ratio ?? null,
                    },
                    swing: firstDesk.ml_10d_up_pct != null ? { prob_up_10d: firstDesk.ml_10d_up_pct } : null,
                  },
            );
          }
        })
        .catch(() => {})
        .finally(() => setLoadingDecision(false));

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
  const decisionByTicker = useMemo(() => {
    const map = new Map<string, DecisionItem>();
    if (!decisionBoard) return map;
    for (const list of [
      decisionBoard.avoids,
      decisionBoard.conflicts,
      decisionBoard.wait_pullback,
      decisionBoard.holdings_actions,
      decisionBoard.buy_now,
    ]) {
      for (const it of list || []) {
        map.set(it.ticker.toUpperCase(), it);
      }
    }
    return map;
  }, [decisionBoard]);

  const activeDecision = decisionByTicker.get(activeSymbol) || null;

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

      {/* Row 3: Primary Cockpit — Left 5 cols Symbol Quant & Trade Plan | Right 7 cols Auto-Aligned Alpha Blotter */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 items-stretch">
        <div className="lg:col-span-5 flex flex-col rounded-[8px] border border-border bg-card overflow-hidden min-w-0">
          {/* Selected Symbol Header */}
          <div className="px-4 py-3 border-b border-border bg-background/35 space-y-2.5">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 tabular-nums">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-lg font-bold tracking-tight text-foreground">{activeSymbol}</span>
                  {selectedMeta?.direction && (
                    <Badge
                      variant="outline"
                      className={`text-[10.5px] px-1.5 py-0 font-semibold ${
                        selectedMeta.direction.includes("SELL") || selectedMeta.direction === "AVOID_BEARISH"
                          ? "border-rose-500/45 text-rose-500 bg-rose-500/10"
                          : "border-emerald-500/45 text-emerald-500 bg-emerald-500/10"
                      }`}
                    >
                      {selectedMeta.direction}
                    </Badge>
                  )}
                </div>
                <div className="flex items-baseline gap-2.5 mt-1 flex-wrap">
                  <span className="text-xl font-bold text-foreground">
                    {selectedMeta?.price != null
                      ? `₹${selectedMeta.price.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`
                      : "—"}
                  </span>
                  {chg != null && (
                    <span className={`text-sm font-semibold ${chg >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                      {chg >= 0 ? "+" : ""}{chg.toFixed(2)}%
                    </span>
                  )}
                  {selectedMeta?.sector && (
                    <span className="text-[12px] text-muted-foreground truncate">{selectedMeta.sector}</span>
                  )}
                </div>
              </div>
              <a
                href={cviewUrl(activeSymbol)}
                className="inline-flex items-center gap-1.5 h-8 px-3 rounded-[6px] bg-primary text-primary-foreground text-[12px] font-semibold hover:bg-[#1e4bd8] transition-colors shrink-0"
                title={`Open ${activeSymbol} in ChartDesk (live DhanHQ v2, drawings, 100+ indicators)`}
              >
                Charts <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            </div>

            <div className="flex items-center gap-1.5 flex-wrap">
              {activeDecision && (
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => setDecisionSheetItem(activeDecision)}
                  className="h-8 px-2.5 text-[12px] gap-1.5 text-accent-foreground"
                >
                  <ShieldCheck className="h-3.5 w-3.5" /> 4-Gate Sheet ({activeDecision.gates_passed}/{activeDecision.gates_total})
                </Button>
              )}
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={trackingPaper}
                onClick={() => void handleTrackPaper()}
                className="h-8 px-2.5 text-[12px] gap-1.5"
              >
                <FlaskConical className="h-3.5 w-3.5" /> Paper ₹50k
              </Button>
              <Link
                href={`/predictor?symbol=${encodeURIComponent(activeSymbol)}`}
                className="inline-flex items-center h-8 px-2.5 rounded-[6px] border border-border bg-background text-[12px] font-medium text-foreground hover:bg-secondary transition-colors"
              >
                6-Model AI →
              </Link>
              <Link
                href={`/predictor?symbol=${encodeURIComponent(activeSymbol)}&tab=debate`}
                className="inline-flex items-center h-8 px-2.5 rounded-[6px] border border-border bg-background text-[12px] font-medium text-muted-foreground hover:text-foreground hover:bg-secondary transition-colors"
              >
                Debate
              </Link>
            </div>
          </div>

          {/* Quick Leader Chips — wraps cleanly with zero clipping or horizontal scroll */}
          {quickChips.length > 0 && (
            <div className="px-4 py-2 border-b border-border flex flex-wrap items-center gap-1.5 bg-background/25">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground mr-0.5">
                Top:
              </span>
              {quickChips.map((q) => (
                <button
                  key={q.ticker}
                  type="button"
                  onClick={() => handleSelectTickerByName(q.ticker)}
                  className={`px-2 py-0.5 rounded-[4px] text-[11.5px] tabular-nums whitespace-nowrap transition-colors ${
                    activeSymbol === q.ticker.toUpperCase()
                      ? "bg-accent text-accent-foreground font-semibold"
                      : "text-muted-foreground hover:text-foreground hover:bg-secondary"
                  }`}
                >
                  {q.ticker} <span className="opacity-75">{q.score >= 0 ? "+" : ""}{q.score.toFixed(1)}</span>
                </button>
              ))}
            </div>
          )}

          {/* Pure-CSS Price Ladder (SL -> Entry -> LTP -> T1 -> T2) */}
          <div className="px-4 py-3.5 space-y-3 flex-1">
            <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
              <span>Execution Ladder</span>
              <span className="text-foreground tabular-nums">
                {tp?.rrRatio != null ? `R:R 1 : ${tp.rrRatio.toFixed(1)}` : "Select signal"}
              </span>
            </div>
            {(() => {
              const vals = [tp?.stopLoss, tp?.entry, selectedMeta?.price, tp?.target1, tp?.target2].filter(
                (v): v is number => typeof v === "number" && Number.isFinite(v) && v > 0,
              );
              const lo = vals.length ? Math.min(...vals) : 0;
              const hi = vals.length ? Math.max(...vals) : 0;
              const span = hi - lo;
              const pct = (v?: number | null) =>
                v != null && span > 0 ? Math.max(0, Math.min(100, ((v - lo) / span) * 100)) : null;
              const pSl = pct(tp?.stopLoss);
              const pEn = pct(tp?.entry);
              const pLtp = pct(selectedMeta?.price);
              const pT1 = pct(tp?.target1);
              const pT2 = pct(tp?.target2);
              return (
                <div className="space-y-2">
                  <div className="relative h-3 rounded-full bg-muted/60 overflow-hidden border border-border/60">
                    {pSl != null && pEn != null && (
                      <div
                        className="absolute inset-y-0 bg-rose-500/25"
                        style={{ left: `${Math.min(pSl, pEn)}%`, width: `${Math.abs(pEn - pSl)}%` }}
                      />
                    )}
                    {pEn != null && (pT2 ?? pT1) != null && (
                      <div
                        className="absolute inset-y-0 bg-emerald-500/25"
                        style={{
                          left: `${Math.min(pEn, (pT2 ?? pT1) as number)}%`,
                          width: `${Math.abs(((pT2 ?? pT1) as number) - pEn)}%`,
                        }}
                      />
                    )}
                    {pSl != null && (
                      <span className="absolute inset-y-0 w-0.5 bg-rose-500" style={{ left: `${pSl}%` }} title={`SL ₹${tp?.stopLoss?.toFixed(1)}`} />
                    )}
                    {pEn != null && (
                      <span className="absolute inset-y-0 w-0.5 bg-sky-400" style={{ left: `${pEn}%` }} title={`Entry ₹${tp?.entry?.toFixed(1)}`} />
                    )}
                    {pT1 != null && (
                      <span className="absolute inset-y-0 w-0.5 bg-emerald-400" style={{ left: `${pT1}%` }} title={`T1 ₹${tp?.target1?.toFixed(1)}`} />
                    )}
                    {pT2 != null && (
                      <span className="absolute inset-y-0 w-0.5 bg-emerald-500" style={{ left: `${pT2}%` }} title={`T2 ₹${tp?.target2?.toFixed(1)}`} />
                    )}
                    {pLtp != null && (
                      <span
                        className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 h-2.5 w-2.5 rounded-full bg-foreground border border-background shadow"
                        style={{ left: `${pLtp}%` }}
                        title={`LTP ₹${selectedMeta?.price?.toFixed(1)}`}
                      />
                    )}
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 tabular-nums">
                    <div className="rounded-[6px] border border-rose-500/35 bg-rose-500/10 px-2.5 py-1.5">
                      <div className="text-[10.5px] font-medium text-muted-foreground uppercase">SL</div>
                      <div className="text-[13px] font-bold text-rose-500">{tp?.stopLoss != null ? `₹${tp.stopLoss.toFixed(1)}` : "—"}</div>
                    </div>
                    <div className="rounded-[6px] border border-border bg-accent/60 px-2.5 py-1.5">
                      <div className="text-[10.5px] font-medium text-muted-foreground uppercase">Entry</div>
                      <div className="text-[13px] font-bold text-foreground">{tp?.entry != null ? `₹${tp.entry.toFixed(1)}` : "—"}</div>
                    </div>
                    <div className="rounded-[6px] border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-1.5">
                      <div className="text-[10.5px] font-medium text-muted-foreground uppercase">T1</div>
                      <div className="text-[13px] font-bold text-emerald-500">{tp?.target1 != null ? `₹${tp.target1.toFixed(1)}` : "—"}</div>
                    </div>
                    <div className="rounded-[6px] border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-1.5">
                      <div className="text-[10.5px] font-medium text-muted-foreground uppercase">T2</div>
                      <div className="text-[13px] font-bold text-emerald-400">{tp?.target2 != null ? `₹${tp.target2.toFixed(1)}` : "—"}</div>
                    </div>
                  </div>
                </div>
              );
            })()}

            {/* Quant Telemetry Grid */}
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 pt-1 tabular-nums">
              <div className="rounded-[6px] border border-border bg-background/40 px-2.5 py-2">
                <div className="text-[10.5px] font-medium text-muted-foreground uppercase">RSI (14)</div>
                <div className="text-[13.5px] font-bold text-foreground mt-0.5">{selectedMeta?.rsi != null ? selectedMeta.rsi.toFixed(1) : "—"}</div>
              </div>
              <div className="rounded-[6px] border border-border bg-background/40 px-2.5 py-2">
                <div className="text-[10.5px] font-medium text-muted-foreground uppercase">Mansfield RS</div>
                <div className={`text-[13.5px] font-bold mt-0.5 ${selectedMeta?.swing?.mansfield_rs_pct != null ? (selectedMeta.swing.mansfield_rs_pct >= 0 ? "text-emerald-500" : "text-rose-500") : "text-foreground"}`}>
                  {selectedMeta?.swing?.mansfield_rs_pct != null
                    ? `${selectedMeta.swing.mansfield_rs_pct >= 0 ? "+" : ""}${selectedMeta.swing.mansfield_rs_pct.toFixed(1)}%`
                    : "—"}
                </div>
              </div>
              <div className="rounded-[6px] border border-border bg-background/40 px-2.5 py-2">
                <div className="text-[10.5px] font-medium text-muted-foreground uppercase">ML 10D Odds</div>
                <div className={`text-[13.5px] font-bold mt-0.5 ${selectedMeta?.swing?.prob_up_10d != null ? (selectedMeta.swing.prob_up_10d >= 55 ? "text-emerald-500" : selectedMeta.swing.prob_up_10d <= 45 ? "text-rose-500" : "text-foreground") : "text-muted-foreground"}`}>
                  {selectedMeta?.swing?.prob_up_10d != null ? `${selectedMeta.swing.prob_up_10d}% UP` : "—"}
                </div>
              </div>
              <div className="rounded-[6px] border border-border bg-background/40 px-2.5 py-2">
                <div className="text-[10.5px] font-medium text-muted-foreground uppercase">Flow / HMM</div>
                <div className="text-[13px] font-bold text-foreground mt-0.5 truncate">
                  {selectedMeta?.flow?.label || selectedMeta?.swing?.hmm_state || "—"}
                </div>
              </div>
              <div className="rounded-[6px] border border-border bg-background/40 px-2.5 py-2">
                <div className="text-[10.5px] font-medium text-muted-foreground uppercase">Near Support</div>
                <div className="text-[13.5px] font-bold text-emerald-500 mt-0.5">
                  {selectedMeta?.supportResistance?.support != null ? `₹${selectedMeta.supportResistance.support.toFixed(1)}` : "—"}
                </div>
              </div>
              <div className="rounded-[6px] border border-border bg-background/40 px-2.5 py-2">
                <div className="text-[10.5px] font-medium text-muted-foreground uppercase">Near Resist</div>
                <div className="text-[13.5px] font-bold text-rose-500 mt-0.5">
                  {selectedMeta?.supportResistance?.resistance != null ? `₹${selectedMeta.supportResistance.resistance.toFixed(1)}` : "—"}
                </div>
              </div>
            </div>

            {selectedMeta?.orderBlock && (
              <div className="rounded-[6px] border border-border bg-background/40 px-3 py-2 text-[12px] tabular-nums flex items-center justify-between gap-2">
                <span className="text-muted-foreground font-medium uppercase text-[11px]">Order Block</span>
                <span className={selectedMeta.orderBlock.bull ? "text-emerald-500 font-semibold" : "text-rose-500 font-semibold"}>
                  {selectedMeta.orderBlock.bull ? "BULL" : "BEAR"} ₹{selectedMeta.orderBlock.bot}–{selectedMeta.orderBlock.top}
                  {selectedMeta.orderBlock.quality != null ? ` · Q${selectedMeta.orderBlock.quality}` : ""}
                </span>
              </div>
            )}
          </div>

          <div className="px-4 py-2 border-t border-border bg-background/30 text-[11.5px] text-muted-foreground flex items-center justify-between gap-2">
            <span>Live candles, drawings &amp; indicators in ChartDesk</span>
            <a href={cviewUrl(activeSymbol)} className="text-accent-foreground font-medium hover:underline shrink-0">Open Charts ↗</a>
          </div>
        </div>

        {/* Exact height match to left card on desktop (lg+); clean scrollable card on mobile/tablet */}
        <div className="lg:col-span-7 min-w-0 lg:relative h-[460px] lg:h-auto">
          <div className="h-full lg:absolute lg:inset-0">
            <AlphaBlotter
              decisionBoard={decisionBoard}
              loadingDecision={loadingDecision}
              recs={recs}
              bottoms={bottoms}
              watchlist={watchlist}
              loadingRecs={loadingRecs}
              loadingBottoms={loadingBottoms}
              loadingWatch={loadingWatch}
              activeTicker={activeSymbol}
              onSelectSymbol={(m) => setSelectedMeta(m)}
              onOpenDecisionSheet={(item) => setDecisionSheetItem(item)}
              onWatchlistChanged={() => void loadWatchlist(true)}
            />
          </div>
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
      <DecisionSheetModal
        item={decisionSheetItem}
        budget={50000}
        onClose={() => setDecisionSheetItem(null)}
      />
    </div>
  );
}
