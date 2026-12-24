"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { getDecisionBoard, getSymbolDecision } from "@/lib/api";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { TickerSearch } from "@/components/TickerSearch";
import {
  DecisionVerdictBadge,
  type DecisionBoardPayload,
  type DecisionItem,
} from "@/components/decision/DecisionVerdictBadge";
import { DecisionSheetModal } from "@/components/decision/DecisionSheetModal";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  AlertTriangle,
  Briefcase,
  CheckCircle2,
  Clock,
  Layers,
  Loader2,
  Radar,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Target,
} from "lucide-react";

const DeepTerminalView = dynamic(
  () =>
    import("@/components/terminal/DeepTerminalView").then(
      (m) => m.DeepTerminalView,
    ),
  {
    ssr: false,
    loading: () => (
      <div className="h-[460px] animate-pulse rounded-lg border border-border/60 bg-muted/30" />
    ),
  },
);

type SecondaryTab = "wait_dip" | "blocked" | "deep";

function fmtInr(v: number | null | undefined, digits = 0): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return `₹${v.toLocaleString("en-IN", { maximumFractionDigits: digits })}`;
}

export default function ActionDeskPage() {
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "unified";

  const [budgetText, setBudgetText] = useState("50000");
  const budget = useMemo(() => {
    const n = Number(budgetText);
    return Number.isFinite(n) && n >= 5000 ? Math.min(10_000_000, n) : 50000;
  }, [budgetText]);

  const [board, setBoard] = useState<DecisionBoardPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [jumpTicker, setJumpTicker] = useState("");
  const [jumpBusy, setJumpBusy] = useState(false);
  const [selectedItem, setSelectedItem] = useState<DecisionItem | null>(null);
  const [secondaryTab, setSecondaryTab] = useState<SecondaryTab>("wait_dip");
  const [filterText, setFilterText] = useState("");
  const [blockedSub, setBlockedSub] = useState<"ALL" | "CONFLICT" | "AVOID">("ALL");

  const hasDataRef = useRef(false);
  const seqRef = useRef(0);
  const secRef = useRef<HTMLDivElement | null>(null);

  const loadBoard = useCallback(
    async (opts?: { force?: boolean; silent?: boolean }) => {
      const seq = ++seqRef.current;
      const force = Boolean(opts?.force);
      const silent = Boolean(opts?.silent);
      if (!silent) {
        setLoadError(null);
        if (force || hasDataRef.current) setRefreshing(true);
        if (!hasDataRef.current) setLoading(true);
      }
      try {
        const payload = (await getDecisionBoard(
          universe,
          budget,
          force,
        )) as DecisionBoardPayload;
        if (seq !== seqRef.current) return;
        hasDataRef.current = true;
        setBoard(payload);
        setLoadError(null);
      } catch (e) {
        if (seq !== seqRef.current) return;
        const msg = errorMessage(e, "Unable to compute Action Desk decisions");
        setLoadError(msg);
        if (!silent) toast.error(msg);
      } finally {
        if (seq === seqRef.current && !silent) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [universe, budget],
  );

  useEffect(() => {
    void loadBoard({ force: false });
  }, [loadBoard]);

  useEffect(() => {
    const onRefreshed = () => {
      if (hasDataRef.current) void loadBoard({ force: false, silent: true });
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [loadBoard]);

  useVisibleInterval(() => {
    if (hasDataRef.current) void loadBoard({ force: false, silent: true });
  }, 15_000);

  const openSymbol = async (raw?: string) => {
    const sym = (raw ?? jumpTicker).trim().toUpperCase();
    if (!sym) return;
    setJumpBusy(true);
    try {
      const res = (await getSymbolDecision(sym, universe, budget, false)) as DecisionItem;
      setSelectedItem(res);
    } catch (e) {
      toast.error(errorMessage(e, `Could not evaluate ${sym}`));
    } finally {
      setJumpBusy(false);
    }
  };

  const q = filterText.trim().toUpperCase();
  const matchesFilter = useCallback(
    (it: DecisionItem) =>
      !q ||
      it.ticker.toUpperCase().includes(q) ||
      it.name.toUpperCase().includes(q) ||
      it.sector.toUpperCase().includes(q),
    [q],
  );

  const buyNowRows = useMemo(
    () => (board?.buy_now || []).filter(matchesFilter),
    [board?.buy_now, matchesFilter],
  );
  const holdingsRows = useMemo(
    () => (board?.holdings_actions || []).filter(matchesFilter),
    [board?.holdings_actions, matchesFilter],
  );
  const waitDipRows = useMemo(
    () => (board?.wait_pullback || []).filter(matchesFilter),
    [board?.wait_pullback, matchesFilter],
  );
  const blockedRows = useMemo(() => {
    const conflicts = board?.conflicts || [];
    const avoids = board?.avoids || [];
    const list =
      blockedSub === "CONFLICT"
        ? conflicts
        : blockedSub === "AVOID"
          ? avoids
          : [...avoids, ...conflicts];
    return list.filter(matchesFilter);
  }, [board?.conflicts, board?.avoids, blockedSub, matchesFilter]);

  const mkt = board?.market;
  const counts = board?.counts;
  const mktTone =
    mkt?.action === "TRADE"
      ? "border-emerald-500/45 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
      : mkt?.action === "STAND_DOWN"
        ? "border-rose-500/45 bg-rose-500/15 text-rose-700 dark:text-rose-300"
        : "border-amber-500/45 bg-amber-500/15 text-amber-700 dark:text-amber-300";

  const jumpToSecondary = (tab: SecondaryTab) => {
    setSecondaryTab(tab);
    secRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div className="p-2.5 sm:p-4 max-w-[1720px] mx-auto space-y-3">
      {/* Row 1: Single Market Call Header + Budget + Symbol Check */}
      <div className="rounded-lg border border-border/80 bg-card/95 p-3 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <h1 className="text-sm sm:text-base font-mono font-bold tracking-tight">
              Action Desk
            </h1>
            {mkt ? (
              <Badge variant="outline" className={`font-mono text-[11px] font-bold ${mktTone}`}>
                {mkt.action === "TRADE"
                  ? "TRADE"
                  : mkt.action === "STAND_DOWN"
                    ? "STAND DOWN"
                    : "SELECTIVE"}
              </Badge>
            ) : (
              <span className="h-5 w-24 rounded bg-muted animate-pulse" />
            )}
            {mkt?.regime && (
              <Badge variant="secondary" className="font-mono text-[10px]">
                {mkt.regime}
              </Badge>
            )}
            {mkt?.fii_bias && (
              <span className="text-[11px] font-mono text-muted-foreground hidden sm:inline">
                FII:{" "}
                <strong className="text-foreground">
                  {mkt.fii_bias}
                  {mkt.fii_net_cr != null
                    ? ` (${mkt.fii_net_cr >= 0 ? "+" : ""}${Math.round(mkt.fii_net_cr)} Cr)`
                    : ""}
                </strong>
              </span>
            )}
            {mkt && mkt.high_impact_events > 0 && (
              <Badge
                variant="outline"
                className="font-mono text-[10px] border-amber-500/40 text-amber-600 dark:text-amber-300 gap-1"
              >
                <AlertTriangle className="h-3 w-3" />
                {mkt.high_impact_events} High-Impact Event{mkt.high_impact_events > 1 ? "s" : ""}
              </Badge>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <div className="flex items-center gap-1 rounded-md border border-border bg-background/70 px-2 h-8 text-[11px] font-mono">
              <span className="text-muted-foreground">Budget ₹</span>
              <Input
                type="number"
                min={5000}
                step={5000}
                value={budgetText}
                onChange={(e) => setBudgetText(e.target.value)}
                aria-label="Buy budget in INR"
                className="h-6 w-20 border-0 bg-transparent px-1 text-xs font-mono shadow-none focus-visible:ring-0"
              />
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                void openSymbol();
              }}
              className="flex items-center gap-1"
            >
              <div className="w-36 sm:w-44">
                <TickerSearch
                  value={jumpTicker}
                  onChange={(v) => setJumpTicker(v.toUpperCase())}
                  placeholder="Check any ticker..."
                  className="h-8 text-xs font-mono bg-background/70"
                />
              </div>
              <Button
                type="submit"
                size="sm"
                className="h-8 px-2.5 text-xs font-mono gap-1"
                disabled={jumpBusy || !jumpTicker.trim()}
              >
                {jumpBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Radar className="h-3.5 w-3.5" />}
                Verdict
              </Button>
            </form>

            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-8 w-8 p-0"
              disabled={refreshing}
              onClick={() => void loadBoard({ force: true })}
              title="Recompute 4-gate decisions"
              aria-label="Refresh Action Desk"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            </Button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground border-t border-border/50 pt-2">
          <p className="truncate">
            {mkt?.headline ||
              "Every stock on this desk passes the same 4 gates: No Falling Knife · ≥2/3 Families Aligned (0 Opposing) · Healthy Entry · R:R ≥ 1.5."}
          </p>
          <span className="font-mono text-[10px] shrink-0">
            Universe: <strong className="text-foreground">{universe.toUpperCase()}</strong>
            {counts ? ` · ${counts.scanned} scanned` : ""}
            {board?.generated_at_epoch
              ? ` · ${new Date(board.generated_at_epoch * 1000).toLocaleTimeString("en-IN", {
                  hour12: false,
                  hour: "2-digit",
                  minute: "2-digit",
                  second: "2-digit",
                })} IST`
              : ""}
          </span>
        </div>
      </div>

      {/* Row 2: 4-Card Summary Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        <button
          type="button"
          onClick={() => {
            const el = document.getElementById("holdings-action-section");
            el?.scrollIntoView({ behavior: "smooth", block: "start" });
          }}
          className="rounded-lg border border-border/80 bg-card/95 p-3 text-left hover:border-primary/40 transition-colors"
        >
          <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
            <span>Holdings Action</span>
            <Briefcase className="h-3.5 w-3.5" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono tabular-nums">
            <span
              className={`text-xl font-bold ${
                (counts?.holdings_attention ?? 0) > 0
                  ? "text-rose-600 dark:text-rose-400"
                  : "text-foreground"
              }`}
            >
              {counts ? counts.holdings_attention : "—"}
            </span>
            <span className="text-[11px] text-muted-foreground">
              need action / {counts?.holdings_total ?? 0} held
            </span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => {
            const el = document.getElementById("buy-now-section");
            el?.scrollIntoView({ behavior: "smooth", block: "start" });
          }}
          className="rounded-lg border border-emerald-500/35 bg-emerald-500/[0.04] p-3 text-left hover:border-emerald-500/60 transition-colors"
        >
          <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-emerald-700 dark:text-emerald-300">
            <span>BUY NOW (4/4 Gates)</span>
            <CheckCircle2 className="h-3.5 w-3.5" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-xl font-bold text-emerald-600 dark:text-emerald-400">
              {counts ? counts.buy_now : "—"}
            </span>
            <span className="text-[11px] text-muted-foreground">
              {counts?.strong_buy ?? 0} Strong Buy (3/3 families)
            </span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => jumpToSecondary("wait_dip")}
          className="rounded-lg border border-amber-500/30 bg-amber-500/[0.04] p-3 text-left hover:border-amber-500/55 transition-colors"
        >
          <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-amber-700 dark:text-amber-300">
            <span>Wait Dip (Extended)</span>
            <Clock className="h-3.5 w-3.5" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-xl font-bold text-amber-600 dark:text-amber-400">
              {counts ? counts.wait_pullback : "—"}
            </span>
            <span className="text-[11px] text-muted-foreground">bullish, do not chase</span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => jumpToSecondary("blocked")}
          className="rounded-lg border border-rose-500/30 bg-rose-500/[0.04] p-3 text-left hover:border-rose-500/55 transition-colors"
        >
          <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-rose-700 dark:text-rose-300">
            <span>Blocked (Conflict / Knife)</span>
            <ShieldAlert className="h-3.5 w-3.5" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-xl font-bold text-rose-600 dark:text-rose-400">
              {counts ? counts.conflict + counts.avoid_or_sell : "—"}
            </span>
            <span className="text-[11px] text-muted-foreground">
              {counts?.conflict ?? 0} conflict · {counts?.avoid_or_sell ?? 0} avoid/sell
            </span>
          </div>
        </button>
      </div>

      {/* Inline error when stale or failed */}
      {loadError && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
          <span className="flex items-center gap-1.5">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            {loadError}
          </span>
          <Button size="sm" variant="outline" className="h-6 text-[11px]" onClick={() => void loadBoard({ force: true })}>
            Retry
          </Button>
        </div>
      )}

      {/* Search bar across desk tables */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="relative w-full sm:w-64">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
          <Input
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            placeholder="Filter tables by ticker or sector..."
            className="h-8 pl-8 text-xs font-mono"
          />
        </div>
        <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-mono">
          <Link
            href="/support-resistance"
            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-border hover:bg-secondary/70 transition-colors"
          >
            <Target className="h-3 w-3 text-emerald-500" /> S/R Buy Zones
          </Link>
          <Link
            href="/orderblocks"
            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-border hover:bg-secondary/70 transition-colors"
          >
            <Layers className="h-3 w-3 text-sky-500" /> Order Blocks
          </Link>
          <Link
            href="/predictor"
            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-border hover:bg-secondary/70 transition-colors"
          >
            <Radar className="h-3 w-3 text-primary" /> 6-Model Proof
          </Link>
        </div>
      </div>

      {/* SECTION 1: Your Holdings Needing Action */}
      <section
        id="holdings-action-section"
        className="rounded-lg border border-border/80 bg-card/95 overflow-hidden"
      >
        <div className="px-3.5 py-2 border-b border-border/70 bg-muted/30 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 font-mono text-xs font-bold">
            <Briefcase className="h-3.5 w-3.5 text-primary" />
            <span>1. Your Holdings — Single Action Per Stock ({holdingsRows.length})</span>
          </div>
          <Link
            href="/equity-portfolio-analysis"
            className="text-[11px] font-mono text-primary hover:underline"
          >
            Open Portfolio &amp; Auto-Sell →
          </Link>
        </div>

        {loading && !board ? (
          <div className="p-6 text-center text-xs text-muted-foreground font-mono animate-pulse">
            Evaluating your holdings through the 4-gate engine…
          </div>
        ) : holdingsRows.length === 0 ? (
          <div className="px-4 py-5 text-xs text-muted-foreground">
            No live holdings matched. Connect Dhan or Kite under{" "}
            <Link href="/equity-portfolio-analysis" className="text-primary hover:underline">
              Holdings
            </Link>{" "}
            to get EXIT / TRIM / WATCH / HOLD verdicts here automatically.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <Table className="min-w-[780px]">
              <TableHeader className="bg-muted/20">
                <TableRow>
                  <TableHead className="text-[11px] font-mono">Stock</TableHead>
                  <TableHead className="text-[11px] font-mono">Your Action</TableHead>
                  <TableHead className="text-[11px] font-mono">Desk Verdict</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">Qty / Avg</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">LTP / Value</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">P&amp;L</TableHead>
                  <TableHead className="text-[11px] font-mono">Why</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {holdingsRows.map((it) => {
                  const h = it.holding!;
                  const pnlPos = (h.pnl ?? 0) >= 0;
                  return (
                    <TableRow
                      key={`h-${it.ticker}`}
                      onClick={() => setSelectedItem(it)}
                      className="cursor-pointer hover:bg-muted/40 transition-colors"
                    >
                      <TableCell className="py-2">
                        <div className="font-mono font-bold text-xs">{it.ticker}</div>
                        <div className="text-[10px] text-muted-foreground truncate max-w-[140px]">
                          {h.source} · {it.sector || "Equity"}
                        </div>
                      </TableCell>
                      <TableCell className="py-2">
                        <DecisionVerdictBadge action={h.holding_action} label={h.holding_action} />
                      </TableCell>
                      <TableCell className="py-2">
                        <DecisionVerdictBadge
                          action={it.action}
                          label={it.action_label}
                          conviction={it.conviction_pct}
                        />
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                        <div>{h.quantity} sh</div>
                        <div className="text-[10px] text-muted-foreground">Avg {fmtInr(h.average_price, 2)}</div>
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                        <div>{fmtInr(it.price, 2)}</div>
                        <div className="text-[10px] text-muted-foreground">{fmtInr(h.current_value)}</div>
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                        <div className={pnlPos ? "text-emerald-600 dark:text-emerald-400 font-semibold" : "text-rose-600 dark:text-rose-400 font-semibold"}>
                          {h.pnl != null ? `${pnlPos ? "+" : ""}${fmtInr(h.pnl)}` : "—"}
                        </div>
                        <div className={`text-[10px] ${pnlPos ? "text-emerald-600/80 dark:text-emerald-400/80" : "text-rose-600/80 dark:text-rose-400/80"}`}>
                          {h.pnl_pct != null ? `${pnlPos ? "+" : ""}${h.pnl_pct.toFixed(1)}%` : ""}
                        </div>
                      </TableCell>
                      <TableCell className="py-2 text-[11px] text-muted-foreground max-w-[300px] truncate">
                        {h.holding_reason}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}
      </section>

      {/* SECTION 2: Clean BUY NOW Picks (4/4 Gates Passed) */}
      <section
        id="buy-now-section"
        className="rounded-lg border border-emerald-500/35 bg-card/95 overflow-hidden"
      >
        <div className="px-3.5 py-2 border-b border-emerald-500/25 bg-emerald-500/[0.06] flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 font-mono text-xs font-bold text-emerald-700 dark:text-emerald-300">
            <ShieldCheck className="h-3.5 w-3.5" />
            <span>2. Clean BUY NOW Picks — All 4 Gates Passed ({buyNowRows.length})</span>
          </div>
          <span className="text-[10px] font-mono text-muted-foreground">
            Click any row for 4-gate proof, 3-family breakdown, chart &amp; 1-click Paper Trade
          </span>
        </div>

        {loading && !board ? (
          <div className="p-8 text-center text-xs text-muted-foreground font-mono animate-pulse">
            Filtering {universe.toUpperCase()} for 0-conflict, 4/4 gate BUY setups…
          </div>
        ) : buyNowRows.length === 0 ? (
          <div className="px-4 py-8 text-center space-y-2">
            <ShieldCheck className="h-6 w-6 text-emerald-500/70 mx-auto" />
            <p className="text-sm font-semibold">
              0 stocks pass all 4 strict gates right now — protect capital.
            </p>
            <p className="text-xs text-muted-foreground max-w-lg mx-auto">
              That is working as designed: when engines disagree, stocks are extended, or R:R is weak, sitting in cash beats forcing bad entries. Review{" "}
              <button
                type="button"
                onClick={() => jumpToSecondary("wait_dip")}
                className="text-amber-600 dark:text-amber-400 underline font-medium"
              >
                Wait Dip ({waitDipRows.length})
              </button>{" "}
              or{" "}
              <button
                type="button"
                onClick={() => jumpToSecondary("blocked")}
                className="text-rose-600 dark:text-rose-400 underline font-medium"
              >
                Blocked ({counts ? counts.conflict + counts.avoid_or_sell : 0})
              </button>{" "}
              below to see why.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <Table className="min-w-[940px]">
              <TableHeader className="bg-muted/20">
                <TableRow>
                  <TableHead className="text-[11px] font-mono">Stock</TableHead>
                  <TableHead className="text-[11px] font-mono">Verdict</TableHead>
                  <TableHead className="text-[11px] font-mono text-center">Families</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">Entry</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">Hard SL</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">Target 1</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">R : R</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">Qty ({fmtInr(budget)})</TableHead>
                  <TableHead className="text-[11px] font-mono text-right">Max Risk</TableHead>
                  <TableHead className="text-[11px] font-mono">Why</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {buyNowRows.map((it) => {
                  const tp = it.trade_plan;
                  return (
                    <TableRow
                      key={it.ticker}
                      onClick={() => setSelectedItem(it)}
                      className="cursor-pointer hover:bg-emerald-500/[0.06] transition-colors"
                    >
                      <TableCell className="py-2">
                        <div className="font-mono font-bold text-xs">{it.ticker}</div>
                        <div className="text-[10px] text-muted-foreground truncate max-w-[140px]">
                          {it.sector || it.name}
                        </div>
                      </TableCell>
                      <TableCell className="py-2">
                        <DecisionVerdictBadge
                          action={it.action}
                          label={it.action_label}
                          conviction={it.conviction_pct}
                        />
                      </TableCell>
                      <TableCell className="py-2 text-center font-mono text-xs font-bold text-emerald-600 dark:text-emerald-400">
                        {it.bull_families}/3
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums font-semibold">
                        {fmtInr(tp.entry, 2)}
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums text-rose-600 dark:text-rose-400">
                        {fmtInr(tp.stop_loss, 2)}
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums text-emerald-600 dark:text-emerald-400">
                        {fmtInr(tp.target_1, 2)}
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums font-bold">
                        {tp.rr_ratio != null ? `1:${tp.rr_ratio.toFixed(2)}` : "—"}
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                        {tp.qty_for_budget || "—"}
                      </TableCell>
                      <TableCell className="py-2 text-right font-mono text-xs tabular-nums text-rose-600 dark:text-rose-400">
                        {fmtInr(tp.max_risk_inr)}
                      </TableCell>
                      <TableCell className="py-2 text-[11px] text-muted-foreground max-w-[260px] truncate">
                        {it.summary}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}
      </section>

      {/* SECTION 3: Tabbed Secondary Views (Noise stays hidden until asked!) */}
      <div ref={secRef} className="space-y-2.5 pt-1">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex flex-wrap items-center rounded-lg border border-border bg-muted/40 p-1 gap-1">
            <button
              type="button"
              onClick={() => setSecondaryTab("wait_dip")}
              className={`px-3 py-1 rounded-md text-xs font-mono transition-colors ${
                secondaryTab === "wait_dip"
                  ? "bg-background font-bold shadow-xs text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              Wait Dip ({waitDipRows.length})
            </button>
            <button
              type="button"
              onClick={() => setSecondaryTab("blocked")}
              className={`px-3 py-1 rounded-md text-xs font-mono transition-colors ${
                secondaryTab === "blocked"
                  ? "bg-background font-bold shadow-xs text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              Conflicts &amp; Avoid ({(board?.conflicts?.length || 0) + (board?.avoids?.length || 0)})
            </button>
            <button
              type="button"
              onClick={() => setSecondaryTab("deep")}
              className={`px-3 py-1 rounded-md text-xs font-mono transition-colors ${
                secondaryTab === "deep"
                  ? "bg-background font-bold shadow-xs text-primary"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              Deep Terminal
            </button>
          </div>

          {secondaryTab === "blocked" && (
            <div className="inline-flex rounded-md border border-border bg-background p-0.5 text-[11px] font-mono">
              {(["ALL", "AVOID", "CONFLICT"] as const).map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setBlockedSub(k)}
                  className={`px-2 py-0.5 rounded ${
                    blockedSub === k
                      ? "bg-secondary font-semibold text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {k === "ALL" ? "All Blocked" : k === "AVOID" ? "Avoid / Sell" : "Conflicts"}
                </button>
              ))}
            </div>
          )}
        </div>

        {secondaryTab === "wait_dip" && (
          <div className="rounded-lg border border-border/80 bg-card/95 overflow-hidden">
            {waitDipRows.length === 0 ? (
              <div className="p-6 text-center text-xs text-muted-foreground">
                No extended bullish stocks waiting for pullback right now.
              </div>
            ) : (
              <div className="overflow-x-auto max-h-[52vh]">
                <Table className="min-w-[780px]">
                  <TableHeader className="sticky top-0 z-10 bg-card">
                    <TableRow className="bg-muted/30">
                      <TableHead className="text-[11px] font-mono">Stock</TableHead>
                      <TableHead className="text-[11px] font-mono">Verdict</TableHead>
                      <TableHead className="text-[11px] font-mono text-right">LTP</TableHead>
                      <TableHead className="text-[11px] font-mono text-right">Above S1</TableHead>
                      <TableHead className="text-[11px] font-mono text-right">Ideal Entry</TableHead>
                      <TableHead className="text-[11px] font-mono text-right">SL / T1</TableHead>
                      <TableHead className="text-[11px] font-mono">Why Waiting</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {waitDipRows.map((it) => (
                      <TableRow
                        key={it.ticker}
                        onClick={() => setSelectedItem(it)}
                        className="cursor-pointer hover:bg-muted/40"
                      >
                        <TableCell className="py-2 font-mono font-bold text-xs">
                          {it.ticker}
                          <div className="text-[10px] font-normal text-muted-foreground truncate max-w-[130px]">
                            {it.sector}
                          </div>
                        </TableCell>
                        <TableCell className="py-2">
                          <DecisionVerdictBadge action={it.action} label={it.action_label} />
                        </TableCell>
                        <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                          {fmtInr(it.price, 2)}
                        </TableCell>
                        <TableCell className="py-2 text-right font-mono text-xs tabular-nums text-amber-600 dark:text-amber-400">
                          {it.dist_s1_pct != null ? `+${it.dist_s1_pct.toFixed(1)}%` : "—"}
                        </TableCell>
                        <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                          {fmtInr(it.trade_plan.entry, 2)}
                        </TableCell>
                        <TableCell className="py-2 text-right font-mono text-[11px] tabular-nums">
                          <span className="text-rose-600 dark:text-rose-400">{fmtInr(it.trade_plan.stop_loss, 1)}</span>
                          {" / "}
                          <span className="text-emerald-600 dark:text-emerald-400">{fmtInr(it.trade_plan.target_1, 1)}</span>
                        </TableCell>
                        <TableCell className="py-2 text-[11px] text-muted-foreground max-w-[280px] truncate">
                          {it.summary}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </div>
        )}

        {secondaryTab === "blocked" && (
          <div className="rounded-lg border border-border/80 bg-card/95 overflow-hidden">
            {blockedRows.length === 0 ? (
              <div className="p-6 text-center text-xs text-muted-foreground">
                No blocked stocks match the current filter.
              </div>
            ) : (
              <div className="overflow-x-auto max-h-[52vh]">
                <Table className="min-w-[780px]">
                  <TableHeader className="sticky top-0 z-10 bg-card">
                    <TableRow className="bg-muted/30">
                      <TableHead className="text-[11px] font-mono">Stock</TableHead>
                      <TableHead className="text-[11px] font-mono">Blocked As</TableHead>
                      <TableHead className="text-[11px] font-mono text-center">Bull / Bear</TableHead>
                      <TableHead className="text-[11px] font-mono text-right">LTP</TableHead>
                      <TableHead className="text-[11px] font-mono text-right">ML 10D UP</TableHead>
                      <TableHead className="text-[11px] font-mono">Why Blocked</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {blockedRows.map((it) => (
                      <TableRow
                        key={it.ticker}
                        onClick={() => setSelectedItem(it)}
                        className="cursor-pointer hover:bg-muted/40"
                      >
                        <TableCell className="py-2 font-mono font-bold text-xs">
                          {it.ticker}
                          <div className="text-[10px] font-normal text-muted-foreground truncate max-w-[130px]">
                            {it.sector}
                          </div>
                        </TableCell>
                        <TableCell className="py-2">
                          <DecisionVerdictBadge action={it.action} label={it.action_label} />
                        </TableCell>
                        <TableCell className="py-2 text-center font-mono text-xs tabular-nums">
                          <span className="text-emerald-600 dark:text-emerald-400">{it.bull_families}</span>
                          {" / "}
                          <span className="text-rose-600 dark:text-rose-400">{it.bear_families}</span>
                        </TableCell>
                        <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                          {fmtInr(it.price, 2)}
                        </TableCell>
                        <TableCell className="py-2 text-right font-mono text-xs tabular-nums">
                          {it.ml_10d_up_pct != null ? `${it.ml_10d_up_pct.toFixed(1)}%` : "—"}
                        </TableCell>
                        <TableCell className="py-2 text-[11px] text-muted-foreground max-w-[340px] truncate">
                          {it.summary}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </div>
        )}

        {secondaryTab === "deep" && (
          <div className="rounded-lg border border-border/60 overflow-hidden bg-background">
            <DeepTerminalView />
          </div>
        )}
      </div>

      {/* Unified Decision Sheet Modal */}
      <DecisionSheetModal
        item={selectedItem}
        budget={budget}
        onClose={() => setSelectedItem(null)}
      />
    </div>
  );
}
