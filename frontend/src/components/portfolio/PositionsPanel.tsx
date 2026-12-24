"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  addPosition,
  deletePosition,
  updatePosition,
} from "@/lib/api";
import { Card, CardContent } from "@/components/ui/card";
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
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { toast } from "sonner";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Loader2,
  Pencil,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { statusColors } from "@/lib/status-colors";

export type Position = {
  tradingsymbol: string;
  exchange: string;
  quantity: number;
  t1_quantity?: number;
  average_price: number;
  last_price?: number | null;
  invested_value?: number;
  current_value?: number;
  pnl?: number;
  pnl_pct?: number;
  day_change?: number;
  day_change_pct?: number;
  allocation_pct?: number;
  source: string;
  notes?: string | null;
};

export type PositionsSummary = {
  total_positions: number;
  total_invested: number;
  total_current: number;
  total_pnl: number;
  total_pnl_pct: number;
  total_day_pnl: number;
  day_pnl_pct: number;
  manual_count: number;
  dhan_count?: number;
  kite_count?: number;
};

export type PositionsView = {
  positions: Position[];
  count: number;
  last_sync: string | null;
  dhan_last_sync?: string | null;
  kite_last_sync?: string | null;
  prices_last_refresh?: string | null;
  summary: PositionsSummary;
};

export type HoldingReviewMeta = {
  tradingsymbol: string;
  exchange?: string;
  sector?: string;
  action?: string;
  reasons?: string[];
  early_warnings?: string[];
  swing_forecast?: {
    forecast_bias?: string;
    prob_up_10d?: number;
    hmm_state?: string;
  } | null;
};

type SortKey = "current_value" | "pnl" | "pnl_pct" | "day_change_pct" | "allocation_pct" | "tradingsymbol";
type SourceFilter = "all" | "dhan" | "kite" | "manual";

const actionStyles: Record<string, string> = {
  HOLD: statusColors.bullish,
  WATCH: statusColors.info,
  REVIEW: statusColors.caution,
  TRIM_CONSIDER: statusColors.orange,
  EXIT_REVIEW: statusColors.bearish,
};

function money(value: number | null | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const n = Number(value);
  const abs = Math.abs(n).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  return n < 0 ? `-₹${abs}` : `₹${abs}`;
}

function ltpMoney(value: number | null | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const n = Number(value);
  return `₹${n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function pct(value: number | null | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const n = Number(value);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function pnlClass(value: number | null | undefined) {
  return Number(value || 0) >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400";
}

type FormState = {
  tradingsymbol: string;
  exchange: string;
  quantity: string;
  average_price: string;
  last_price: string;
  notes: string;
};

const emptyForm: FormState = {
  tradingsymbol: "",
  exchange: "NSE",
  quantity: "",
  average_price: "",
  last_price: "",
  notes: "",
};

export function PositionsPanel({
  view,
  reviewHoldings = [],
  dhanConnected,
  kiteConnected = false,
  onReload,
}: {
  view: PositionsView | null;
  reviewHoldings?: HoldingReviewMeta[];
  dhanConnected: boolean;
  kiteConnected?: boolean;
  onReload: () => Promise<void>;
}) {
  const [search, setSearch] = useState("");
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>("all");
  const [sortKey, setSortKey] = useState<SortKey>("current_value");
  const [sortAsc, setSortAsc] = useState(false);

  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<Position | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);

  const reviewBySymbol = useMemo(() => {
    const map = new Map<string, HoldingReviewMeta>();
    for (const h of reviewHoldings) {
      if (h.tradingsymbol) {
        map.set(h.tradingsymbol.toUpperCase(), h);
      }
    }
    return map;
  }, [reviewHoldings]);

  const summary = view?.summary;
  const positions = useMemo(() => view?.positions || [], [view?.positions]);

  const filteredAndSorted = useMemo(() => {
    const q = search.trim().toUpperCase();
    const list = positions.filter((p) => {
      const src = (p.source || "manual").toLowerCase();
      if (sourceFilter !== "all" && src !== sourceFilter) return false;
      if (q) {
        const rev = reviewBySymbol.get(p.tradingsymbol.toUpperCase());
        const sec = (rev?.sector || "").toUpperCase();
        if (!p.tradingsymbol.toUpperCase().includes(q) && !sec.includes(q)) return false;
      }
      return true;
    });

    list.sort((a, b) => {
      if (sortKey === "tradingsymbol") {
        return sortAsc
          ? a.tradingsymbol.localeCompare(b.tradingsymbol)
          : b.tradingsymbol.localeCompare(a.tradingsymbol);
      }
      const av = a[sortKey];
      const bv = b[sortKey];
      const aOk = av != null && Number.isFinite(Number(av));
      const bOk = bv != null && Number.isFinite(Number(bv));
      if (!aOk && !bOk) return 0;
      if (!aOk) return 1;
      if (!bOk) return -1;
      return sortAsc ? Number(av) - Number(bv) : Number(bv) - Number(av);
    });
    return list;
  }, [positions, search, sourceFilter, sortKey, sortAsc, reviewBySymbol]);

  const toggleSort = (nextKey: SortKey) => {
    if (sortKey === nextKey) {
      setSortAsc((prev) => !prev);
    } else {
      setSortKey(nextKey);
      setSortAsc(nextKey === "tradingsymbol");
    }
  };

  const SortIcon = ({ col }: { col: SortKey }) => {
    if (sortKey !== col) return <ArrowUpDown className="h-3 w-3 opacity-40" />;
    return sortAsc ? <ArrowUp className="h-3 w-3 text-primary" /> : <ArrowDown className="h-3 w-3 text-primary" />;
  };

  const openAdd = () => {
    setEditing(null);
    setForm(emptyForm);
    setDialogOpen(true);
  };

  const openEdit = (p: Position) => {
    setEditing(p);
    setForm({
      tradingsymbol: p.tradingsymbol,
      exchange: p.exchange || "NSE",
      quantity: String(p.quantity ?? ""),
      average_price: String(p.average_price ?? ""),
      last_price: p.last_price != null ? String(p.last_price) : "",
      notes: p.notes || "",
    });
    setDialogOpen(true);
  };

  const handleSave = async () => {
    const quantity = Number(form.quantity);
    const averagePrice = Number(form.average_price);
    if (!editing && !form.tradingsymbol.trim()) {
      toast.error("Symbol is required");
      return;
    }
    if (!quantity || quantity <= 0 || !averagePrice || averagePrice <= 0) {
      toast.error("Quantity and average price must be greater than zero");
      return;
    }
    setSaving(true);
    try {
      const lastPrice = form.last_price.trim() ? Number(form.last_price) : null;
      if (lastPrice !== null && (!Number.isFinite(lastPrice) || lastPrice <= 0)) {
        toast.error("Last price must be a positive number");
        setSaving(false);
        return;
      }
      if (editing) {
        await updatePosition(editing.exchange, editing.tradingsymbol, {
          quantity,
          average_price: averagePrice,
          last_price: lastPrice,
          notes: form.notes.trim() || null,
        });
        toast.success(`${editing.tradingsymbol} updated`);
      } else {
        await addPosition({
          tradingsymbol: form.tradingsymbol.trim().toUpperCase(),
          exchange: form.exchange.trim().toUpperCase() || "NSE",
          quantity,
          average_price: averagePrice,
          last_price: lastPrice,
          notes: form.notes.trim() || null,
        });
        toast.success(`${form.tradingsymbol.trim().toUpperCase()} added`);
      }
      setDialogOpen(false);
      await onReload();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to save position");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (p: Position) => {
    if (!window.confirm(`Delete ${p.tradingsymbol} (${p.exchange}) from stored positions?`)) return;
    setDeleting(`${p.exchange}-${p.tradingsymbol}`);
    try {
      await deletePosition(p.exchange, p.tradingsymbol);
      toast.success(`${p.tradingsymbol} removed`);
      await onReload();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to delete position");
    } finally {
      setDeleting(null);
    }
  };

  const dhanCount = summary?.dhan_count || 0;
  const kiteCount = summary?.kite_count || 0;
  const manualCount = summary?.manual_count || 0;

  return (
    <div className="space-y-3">
      {/* Unified Filter, Search & Add Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              ["all", `All (${positions.length})`],
              ["dhan", `Dhan (${dhanCount})`],
              ["kite", `Kite (${kiteCount})`],
              ["manual", `Manual (${manualCount})`],
            ] as const
          ).map(([key, label]) => (
            <Button
              key={key}
              type="button"
              size="sm"
              variant={sourceFilter === key ? "default" : "outline"}
              className="h-7 px-2.5 text-xs"
              onClick={() => setSourceFilter(key)}
            >
              {label}
            </Button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter ticker or sector..."
              className="h-7 pl-8 text-xs w-44 sm:w-52"
            />
          </div>
          <Button variant="outline" size="sm" className="h-7 text-xs" onClick={openAdd}>
            <Plus className="h-3.5 w-3.5 mr-1" /> Add Position
          </Button>
        </div>
      </div>

      {/* Single Unified Holdings + Review Intelligence Table */}
      <Card>
        <CardContent className="p-0">
          <Table className="min-w-[820px]">
            <TableHeader className="sticky top-0 z-10 bg-card">
              <TableRow>
                <TableHead>
                  <button
                    type="button"
                    onClick={() => toggleSort("tradingsymbol")}
                    className="inline-flex items-center gap-1 font-medium hover:text-foreground"
                  >
                    Ticker <SortIcon col="tradingsymbol" />
                  </button>
                </TableHead>
                <TableHead>Broker</TableHead>
                <TableHead className="text-right">Qty</TableHead>
                <TableHead className="text-right">Avg → LTP</TableHead>
                <TableHead className="text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort("day_change_pct")}
                    className="inline-flex items-center gap-1 font-medium hover:text-foreground"
                  >
                    Day % <SortIcon col="day_change_pct" />
                  </button>
                </TableHead>
                <TableHead className="text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort("current_value")}
                    className="inline-flex items-center gap-1 font-medium hover:text-foreground"
                  >
                    Value <SortIcon col="current_value" />
                  </button>
                </TableHead>
                <TableHead className="text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort("allocation_pct")}
                    className="inline-flex items-center gap-1 font-medium hover:text-foreground"
                  >
                    Alloc <SortIcon col="allocation_pct" />
                  </button>
                </TableHead>
                <TableHead className="text-right">
                  <div className="inline-flex items-center justify-end gap-1.5">
                    <button
                      type="button"
                      onClick={() => toggleSort("pnl")}
                      className="inline-flex items-center gap-1 font-medium hover:text-foreground"
                    >
                      Total P&amp;L <SortIcon col="pnl" />
                    </button>
                    <button
                      type="button"
                      onClick={() => toggleSort("pnl_pct")}
                      className="inline-flex items-center gap-0.5 text-[10px] font-mono text-muted-foreground hover:text-foreground"
                      title="Sort by P&L %"
                    >
                      (%) <SortIcon col="pnl_pct" />
                    </button>
                  </div>
                </TableHead>
                <TableHead>Review / Signal</TableHead>
                <TableHead className="text-right">Edit</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filteredAndSorted.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={10} className="text-center py-10 text-muted-foreground text-sm">
                    {positions.length === 0 ? (
                      <>
                        No positions stored yet.{" "}
                        {dhanConnected || kiteConnected
                          ? "Click Sync Dhan or Sync Kite in the bar above to import your holdings."
                          : "Add a manual position or connect Dhan / Kite in the bar above."}
                      </>
                    ) : (
                      "No holdings match your current filter."
                    )}
                  </TableCell>
                </TableRow>
              ) : (
                filteredAndSorted.map((p) => {
                  const rev = reviewBySymbol.get(p.tradingsymbol.toUpperCase());
                  return (
                    <TableRow key={`${p.exchange}-${p.tradingsymbol}`}>
                      <TableCell>
                        <div className="font-semibold">
                          <Link
                            href={`/technicals?symbol=${encodeURIComponent(p.tradingsymbol)}`}
                            className="hover:underline text-foreground"
                          >
                            {p.tradingsymbol}
                          </Link>
                        </div>
                        <div className="text-[11px] text-muted-foreground">
                          {rev?.sector || p.exchange}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant="outline"
                          className={`text-[10px] ${
                            p.source === "dhan"
                              ? statusColors.info
                              : p.source === "kite"
                                ? statusColors.orange
                                : statusColors.neutral
                          }`}
                        >
                          {p.source === "dhan" ? "DHAN" : p.source === "kite" ? "KITE" : "MANUAL"}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs">
                        <div>{p.quantity}</div>
                        {(p.t1_quantity || 0) > 0 && (
                          <div className="text-[10px] text-amber-600 dark:text-amber-400">
                            +{p.t1_quantity} T1
                          </div>
                        )}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs whitespace-nowrap">
                        <div className="text-muted-foreground text-[11px]">{ltpMoney(p.average_price)}</div>
                        <div className="font-semibold">{ltpMoney(p.last_price)}</div>
                      </TableCell>
                      <TableCell className={`text-right font-mono text-xs ${pnlClass(p.day_change_pct)}`}>
                        {pct(p.day_change_pct)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs font-semibold">
                        {money(p.current_value)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs">
                        {Number(p.allocation_pct || 0).toFixed(1)}%
                      </TableCell>
                      <TableCell className={`text-right font-mono text-xs ${pnlClass(p.pnl)}`}>
                        <div className="font-semibold">{money(p.pnl)}</div>
                        <div className="text-[10px]">{pct(p.pnl_pct)}</div>
                      </TableCell>
                      <TableCell className="text-xs max-w-[230px]">
                        {rev ? (
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-1">
                              <Badge
                                variant="outline"
                                className={`text-[10px] ${actionStyles[rev.action || "WATCH"] || statusColors.neutral}`}
                              >
                                {rev.action || "WATCH"}
                              </Badge>
                              {rev.swing_forecast?.prob_up_10d != null && (
                                <span
                                  className={`text-[10px] font-mono font-semibold ${
                                    rev.swing_forecast.prob_up_10d >= 56
                                      ? "text-emerald-600 dark:text-emerald-400"
                                      : rev.swing_forecast.prob_up_10d <= 44
                                        ? "text-rose-600 dark:text-rose-400"
                                        : "text-muted-foreground"
                                  }`}
                                >
                                  10D {rev.swing_forecast.prob_up_10d >= 50 ? `UP ${Math.round(rev.swing_forecast.prob_up_10d * 10) / 10}%` : `DN ${Math.round((100 - rev.swing_forecast.prob_up_10d) * 10) / 10}%`}
                                </span>
                              )}
                            </div>
                            {rev.reasons && rev.reasons.length > 0 && (
                              <p
                                className="text-[11px] text-muted-foreground truncate"
                                title={rev.reasons.join(" ")}
                              >
                                {rev.reasons[0]}
                              </p>
                            )}
                          </div>
                        ) : (
                          <span className="text-[11px] text-muted-foreground truncate block" title={p.notes || ""}>
                            {p.notes || "Run Review for AI action"}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="text-right whitespace-nowrap">
                        <div className="flex justify-end gap-1">
                          <Button variant="ghost" size="icon-xs" onClick={() => openEdit(p)} title="Edit">
                            <Pencil className="h-3 w-3" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon-xs"
                            onClick={() => handleDelete(p)}
                            disabled={deleting === `${p.exchange}-${p.tradingsymbol}`}
                            title="Delete"
                          >
                            {deleting === `${p.exchange}-${p.tradingsymbol}` ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <Trash2 className="h-3 w-3" />
                            )}
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{editing ? `Edit ${editing.tradingsymbol}` : "Add Position"}</DialogTitle>
            <DialogDescription>
              {editing
                ? "Update quantity, average price, last price, or notes."
                : "Track a position manually. It will not be affected by DhanHQ or Kite sync."}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            {!editing && (
              <div className="grid grid-cols-[1fr_100px] gap-3">
                <div>
                  <label className="text-[11px] text-muted-foreground block mb-1">Symbol</label>
                  <Input
                    placeholder="RELIANCE"
                    value={form.tradingsymbol}
                    onChange={(e) => setForm({ ...form, tradingsymbol: e.target.value.toUpperCase() })}
                  />
                </div>
                <div>
                  <label className="text-[11px] text-muted-foreground block mb-1">Exchange</label>
                  <Input
                    placeholder="NSE"
                    value={form.exchange}
                    onChange={(e) => setForm({ ...form, exchange: e.target.value.toUpperCase() })}
                  />
                </div>
              </div>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">Quantity</label>
                <Input
                  placeholder="Qty"
                  type="number"
                  min={1}
                  value={form.quantity}
                  onChange={(e) => setForm({ ...form, quantity: e.target.value })}
                />
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">Avg Price (₹)</label>
                <Input
                  placeholder="Avg price"
                  type="number"
                  min={0.01}
                  step="0.05"
                  value={form.average_price}
                  onChange={(e) => setForm({ ...form, average_price: e.target.value })}
                />
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">LTP (Optional)</label>
                <Input
                  placeholder="Auto"
                  type="number"
                  min={0.01}
                  step="0.05"
                  value={form.last_price}
                  onChange={(e) => setForm({ ...form, last_price: e.target.value })}
                />
              </div>
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Notes (Optional)</label>
              <Input
                placeholder="Notes"
                value={form.notes}
                onChange={(e) => setForm({ ...form, notes: e.target.value })}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)} disabled={saving}>
              Cancel
            </Button>
            <Button onClick={handleSave} disabled={saving}>
              {saving ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : null}
              {editing ? "Save Changes" : "Add Position"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
