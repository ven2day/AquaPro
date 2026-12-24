"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { getMasterUniverse, getSectorUniverses } from "@/lib/api";
import { useRecommendationWorkflowStore, useUniverseStore } from "@/lib/store";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { SwingersScreenerPanel } from "@/components/universes/SwingersScreenerPanel";
import { toast } from "sonner";
import {
  CandlestickChart,
  CopyPlus,
  Download,
  FileSpreadsheet,
  Filter,
  Flame,
  Layers,
  Radar,
  Radio,
  Search,
  Sparkles,
} from "lucide-react";

type MasterSymbolRow = {
  symbol: string;
  sector: string;
  in_nifty50: boolean;
  in_nifty100: boolean;
  in_619_csv: boolean;
  in_custom_csv: boolean;
  csv_lists: string[];
};

type MasterPayload = {
  slug: string;
  total_unique: number;
  raw_combined_before_dedup: number;
  duplicates_removed: number;
  counts: {
    all: number;
    nifty50: number;
    nifty100: number;
    sectors_619: number;
    my_csv: number;
  };
  custom_lists: { slug: string; label: string; count: number }[];
  symbols: MasterSymbolRow[];
};

type SectorItem = {
  slug: string;
  name: string;
  short_name: string;
  label: string;
  count: number;
  symbols: string[];
  csv_text: string;
};

type SectorsPayload = {
  total_sectors: number;
  total_symbols: number;
  all_slug: string;
  sectors: SectorItem[];
};

type MasterFilter = "all" | "my_csv" | "nifty50" | "nifty100" | "sectors_619";

export function UniversesDirectoryView() {
  const router = useRouter();
  const workflow = useRecommendationWorkflowStore();
  const { items: universeItems, fetchUniverses, saveCsvUniverse } = useUniverseStore();

  const [master, setMaster] = useState<MasterPayload | null>(null);
  const [payload, setPayload] = useState<SectorsPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [scopeFilter, setScopeFilter] = useState<MasterFilter>("all");
  const [sectorFilter, setSectorFilter] = useState<string>("ALL");
  const [csvListFilter, setCsvListFilter] = useState<string>("ALL");
  const [query, setQuery] = useState("");
  const [showAllRows, setShowAllRows] = useState(false);
  const [expandedSlug, setExpandedSlug] = useState<string | null>(null);
  const [copyingSlug, setCopyingSlug] = useState<string | null>(null);

  const loadDirectory = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [mRes, sRes] = await Promise.allSettled([
        getMasterUniverse(),
        getSectorUniverses(),
      ]);
      if (mRes.status === "fulfilled" && mRes.value) {
        setMaster(mRes.value as MasterPayload);
      }
      if (sRes.status === "fulfilled" && sRes.value) {
        setPayload(sRes.value as SectorsPayload);
      }
      if (mRes.status === "rejected" && sRes.status === "rejected") {
        setLoadError("Failed to load stock directory & sector lists.");
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchUniverses();
    void loadDirectory();
  }, [fetchUniverses, loadDirectory]);

  const customLists = useMemo(() => universeItems.filter((u) => u.is_custom), [universeItems]);
  const activeCsvListFilter =
    csvListFilter !== "ALL" && customLists.some((c) => c.label === csvListFilter) ? csvListFilter : "ALL";

  const sectorNames = useMemo(() => {
    const names = new Set<string>();
    for (const row of master?.symbols || []) {
      if (row.sector) names.add(row.sector);
    }
    return Array.from(names).sort();
  }, [master]);

  const filteredMasterRows = useMemo(() => {
    const rows = master?.symbols || [];
    const q = query.trim().toUpperCase();
    return rows.filter((row) => {
      if (scopeFilter === "my_csv" && !row.in_custom_csv) return false;
      if (scopeFilter === "nifty50" && !row.in_nifty50) return false;
      if (scopeFilter === "nifty100" && !row.in_nifty100) return false;
      if (scopeFilter === "sectors_619" && !row.in_619_csv) return false;
      if (sectorFilter !== "ALL" && row.sector !== sectorFilter) return false;
      if (activeCsvListFilter !== "ALL" && !row.csv_lists.includes(activeCsvListFilter)) return false;
      if (q) {
        const hitSym = row.symbol.toUpperCase().includes(q);
        const hitSec = row.sector.toUpperCase().includes(q);
        const hitCsv = row.csv_lists.some((c) => c.toUpperCase().includes(q));
        if (!hitSym && !hitSec && !hitCsv) return false;
      }
      return true;
    });
  }, [master, scopeFilter, sectorFilter, activeCsvListFilter, query]);

  const visibleRows = useMemo(
    () => (showAllRows ? filteredMasterRows : filteredMasterRows.slice(0, 100)),
    [filteredMasterRows, showAllRows],
  );

  const filteredSectors = useMemo(() => {
    const q = query.trim().toUpperCase();
    const list = payload?.sectors || [];
    if (!q) return list;
    return list.filter(
      (s) =>
        s.name.toUpperCase().includes(q) ||
        s.short_name.toUpperCase().includes(q) ||
        s.symbols.some((sym) => sym.includes(q)),
    );
  }, [payload, query]);

  const activeLaunchSlug = useMemo(() => {
    if (scopeFilter === "nifty50") return "nifty50";
    if (scopeFilter === "nifty100") return "nifty100";
    if (scopeFilter === "sectors_619") return payload?.all_slug || "all_csv_sectors";
    if (scopeFilter === "my_csv" && customLists.length > 0) return customLists[0].slug;
    if (sectorFilter !== "ALL" && payload?.sectors) {
      const matchedSec = payload.sectors.find((s) => s.short_name === sectorFilter || s.name === sectorFilter);
      if (matchedSec) return matchedSec.slug;
    }
    return "unified";
  }, [scopeFilter, sectorFilter, customLists, payload]);

  const jumpWithUniverse = (
    slug: string,
    dest: "/recommendations" | "/predictor" | "/orderblocks" | "/strategies" | "/scanner",
  ) => {
    workflow.setUniverse(slug);
    router.push(dest === "/predictor" ? "/predictor?tab=setups" : dest);
  };

  const downloadFilteredCsv = () => {
    if (filteredMasterRows.length === 0) return;
    const lines = [
      "Symbol,Sector,Nifty50,Nifty100,NSE619,MyCSV",
      ...filteredMasterRows.map(
        (r) =>
          `${r.symbol},"${(r.sector || "").replaceAll('"', '""')}",${r.in_nifty50 ? "Y" : "N"},${r.in_nifty100 ? "Y" : "N"},${r.in_619_csv ? "Y" : "N"},"${r.csv_lists.join(";").replaceAll('"', '""')}"`,
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `aquapro_${scopeFilter}_${filteredMasterRows.length}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const downloadSectorCsv = (sec: SectorItem) => {
    const blob = new Blob([sec.csv_text], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${sec.slug}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const copySectorToMyCsv = async (sec: SectorItem) => {
    setCopyingSlug(sec.slug);
    try {
      await saveCsvUniverse(`My ${sec.short_name}`, sec.csv_text);
      toast.success(`Saved "My ${sec.short_name}" (${sec.count} stocks) to your My CSV lists.`);
      void loadDirectory();
    } catch {
      toast.error("Failed to copy sector to My CSV");
    } finally {
      setCopyingSlug(null);
    }
  };

  const counts = master?.counts || {
    all: payload?.total_symbols ?? 625,
    nifty50: 50,
    nifty100: 100,
    sectors_619: payload?.total_symbols ?? 619,
    my_csv: 0,
  };

  return (
    <div className="p-4 sm:p-6 space-y-5 max-w-[1440px] mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
              <FileSpreadsheet className="h-6 w-6 text-primary" />
              Unified Stock Directory &amp; CSV Lists
            </h1>
            <Badge variant="outline" className="font-mono text-[11px]">
              {master
                ? `${master.total_unique} Unique Equities · ${master.duplicates_removed} Duplicates Merged`
                : "Deduplicated Master"}
            </Badge>
          </div>
          <p className="text-xs sm:text-sm text-muted-foreground mt-0.5">
            One deduplicated NSE master list across NIFTY 50, NIFTY 100, 619 Sector Equities, and My CSV — filter instantly without duplicated symbols.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={() => jumpWithUniverse(activeLaunchSlug, "/recommendations")} className="gap-1.5">
            <Radio className="h-3.5 w-3.5" />
            Live Signals
          </Button>
          <Button size="sm" variant="outline" onClick={() => jumpWithUniverse(activeLaunchSlug, "/predictor")} className="gap-1.5">
            <Radar className="h-3.5 w-3.5" />
            Predict Setups
          </Button>
          <Button size="sm" variant="outline" onClick={() => jumpWithUniverse(activeLaunchSlug, "/orderblocks")} className="gap-1.5">
            <Layers className="h-3.5 w-3.5" />
            Order Blocks
          </Button>
        </div>
      </div>

      {customLists.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs px-1">
          <Sparkles className="h-3.5 w-3.5 text-primary" />
          <span className="text-muted-foreground">My CSVs:</span>
          {customLists.map((c) => (
            <Badge key={c.slug} variant="secondary" className="font-mono text-[11px]">
              {c.label} ({c.count})
            </Badge>
          ))}
        </div>
      )}

      <Tabs defaultValue="directory" className="space-y-4">
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="directory">Unified Master ({counts.all})</TabsTrigger>
          <TabsTrigger value="sectors">15 NSE Sectors</TabsTrigger>
          <TabsTrigger value="swingers" className="gap-1.5">
            <Flame className="h-3.5 w-3.5 text-amber-500" />
            High-Swing Screener
          </TabsTrigger>
        </TabsList>

        <TabsContent value="directory" className="space-y-4 mt-0">
          {/* Unified Filter Bar */}
          <Card className="py-0">
            <CardContent className="p-3.5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-xs font-medium text-muted-foreground inline-flex items-center gap-1 mr-1">
                    <Filter className="h-3.5 w-3.5" /> Filter:
                  </span>
                  {(
                    [
                      { key: "all", label: `All Unique (${counts.all})` },
                      { key: "my_csv", label: `My CSV (${counts.my_csv})` },
                      { key: "nifty50", label: `NIFTY 50 (${counts.nifty50})` },
                      { key: "nifty100", label: `NIFTY 100 (${counts.nifty100})` },
                      { key: "sectors_619", label: `619 NSE (${counts.sectors_619})` },
                    ] as const
                  ).map((f) => (
                    <Button
                      key={f.key}
                      type="button"
                      size="sm"
                      variant={scopeFilter === f.key ? "default" : "outline"}
                      className="h-7 text-xs"
                      onClick={() => {
                        setScopeFilter(f.key);
                        setShowAllRows(false);
                      }}
                    >
                      {f.label}
                    </Button>
                  ))}
                </div>

                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-7 text-xs gap-1"
                  onClick={downloadFilteredCsv}
                  disabled={filteredMasterRows.length === 0}
                >
                  <Download className="h-3.5 w-3.5" />
                  Export ({filteredMasterRows.length})
                </Button>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <div className="relative flex-1 min-w-[220px] max-w-sm">
                  <Search className="h-4 w-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
                  <Input
                    value={query}
                    onChange={(e) => {
                      setQuery(e.target.value);
                      setShowAllRows(false);
                    }}
                    placeholder="Search symbol, sector, or CSV list..."
                    className="pl-9 h-8 text-xs"
                  />
                </div>

                <select
                  aria-label="Filter by Sector"
                  value={sectorFilter}
                  onChange={(e) => {
                    setSectorFilter(e.target.value);
                    setShowAllRows(false);
                  }}
                  className="h-8 rounded-md border border-input bg-background px-2.5 text-xs"
                >
                  <option value="ALL">All Sectors ({sectorNames.length})</option>
                  {sectorNames.map((sec) => (
                    <option key={sec} value={sec}>
                      {sec}
                    </option>
                  ))}
                </select>

                {customLists.length > 0 && (
                  <select
                    aria-label="Filter by CSV List"
                    value={activeCsvListFilter}
                    onChange={(e) => {
                      setCsvListFilter(e.target.value);
                      setShowAllRows(false);
                    }}
                    className="h-8 rounded-md border border-input bg-background px-2.5 text-xs"
                  >
                    <option value="ALL">All CSV Lists ({customLists.length})</option>
                    {customLists.map((c) => (
                      <option key={c.slug} value={c.label}>
                        {c.label} ({c.count})
                      </option>
                    ))}
                  </select>
                )}

                {(scopeFilter !== "all" || sectorFilter !== "ALL" || csvListFilter !== "ALL" || query) && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="h-8 text-xs"
                    onClick={() => {
                      setScopeFilter("all");
                      setSectorFilter("ALL");
                      setCsvListFilter("ALL");
                      setQuery("");
                      setShowAllRows(false);
                    }}
                  >
                    Reset
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Deduplicated Master Table */}
          <Card className="py-0">
            <CardContent className="p-0">
              {loading && !master ? (
                <div className="py-12 text-center text-sm text-muted-foreground">Loading unified equity directory...</div>
              ) : loadError && !master ? (
                <div className="py-12 text-center space-y-3">
                  <p className="text-sm text-rose-500">{loadError}</p>
                  <Button size="sm" variant="outline" onClick={() => void loadDirectory()}>
                    Retry
                  </Button>
                </div>
              ) : filteredMasterRows.length === 0 ? (
                <div className="py-12 text-center text-sm text-muted-foreground">
                  {scopeFilter === "my_csv" && counts.my_csv === 0
                    ? 'No custom CSV uploaded yet. Click "+ CSV" above to add your watchlist.'
                    : "No symbols match the current filter."}
                </div>
              ) : (
                <>
                  <div className="overflow-x-auto max-h-[68vh]">
                  <Table className="min-w-[640px]">
                    <TableHeader className="sticky top-0 z-10 bg-card">
                      <TableRow>
                        <TableHead className="w-12">#</TableHead>
                        <TableHead>Symbol</TableHead>
                        <TableHead>Sector</TableHead>
                        <TableHead>Membership (Deduplicated)</TableHead>
                        <TableHead className="text-right">Quick Actions</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {visibleRows.map((row, idx) => (
                        <TableRow key={row.symbol}>
                          <TableCell className="text-xs text-muted-foreground tabular-nums">{idx + 1}</TableCell>
                          <TableCell className="font-mono font-semibold text-sm">{row.symbol}</TableCell>
                          <TableCell className="text-xs text-muted-foreground">{row.sector}</TableCell>
                          <TableCell>
                            <div className="flex flex-wrap gap-1">
                              {row.in_nifty50 && (
                                <Badge variant="outline" className="text-[10px] border-blue-500/40 bg-blue-500/10 text-blue-600 dark:text-blue-300">
                                  NIFTY 50
                                </Badge>
                              )}
                              {row.in_nifty100 && !row.in_nifty50 && (
                                <Badge variant="outline" className="text-[10px] border-indigo-500/40 bg-indigo-500/10 text-indigo-600 dark:text-indigo-300">
                                  NIFTY 100
                                </Badge>
                              )}
                              {row.in_619_csv && (
                                <Badge variant="outline" className="text-[10px] text-muted-foreground">
                                  619 NSE
                                </Badge>
                              )}
                              {row.csv_lists.map((lbl) => (
                                <Badge
                                  key={lbl}
                                  variant="outline"
                                  className="text-[10px] border-cyan-500/40 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300"
                                >
                                  CSV: {lbl}
                                </Badge>
                              ))}
                            </div>
                          </TableCell>
                          <TableCell className="text-right">
                            <div className="inline-flex items-center gap-1">
                              <Link
                                href={`/predictor?symbol=${encodeURIComponent(row.symbol)}`}
                                className="inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] hover:bg-accent"
                              >
                                <Radar className="h-3 w-3" /> Predict
                              </Link>
                              <Link
                                href={`/technicals?tab=sr&symbol=${encodeURIComponent(row.symbol)}`}
                                className="inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] hover:bg-accent"
                              >
                                <CandlestickChart className="h-3 w-3" /> S/R
                              </Link>
                              <Link
                                href={`/analysis?ticker=${encodeURIComponent(row.symbol)}`}
                                className="inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] hover:bg-accent"
                              >
                                AI
                              </Link>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                  </div>

                  {filteredMasterRows.length > 100 && (
                    <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 border-t text-xs text-muted-foreground">
                      <span>
                        Showing {visibleRows.length} of {filteredMasterRows.length} unique symbols
                      </span>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-7 text-xs"
                        onClick={() => setShowAllRows((s) => !s)}
                      >
                        {showAllRows ? "Show First 100" : `Show All ${filteredMasterRows.length}`}
                      </Button>
                    </div>
                  )}
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="sectors" className="space-y-4 mt-0">
          {loading ? (
            <div className="py-12 text-center text-sm text-muted-foreground">Loading 15 NSE Sector CSVs...</div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {filteredSectors.map((sec) => {
                const isExpanded = expandedSlug === sec.slug || Boolean(query.trim());
                const shownSyms = isExpanded ? sec.symbols : sec.symbols.slice(0, 14);
                const extraCount = sec.symbols.length - shownSyms.length;
                return (
                  <Card key={sec.slug} className="flex flex-col justify-between">
                    <CardHeader className="pb-2">
                      <CardTitle className="text-base flex items-center justify-between gap-2">
                        <span className="truncate">{sec.name}</span>
                        <Badge variant="secondary" className="font-mono shrink-0">
                          {sec.count}
                        </Badge>
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-3 flex-1 flex flex-col justify-between">
                      <div className="flex flex-wrap gap-1">
                        {shownSyms.map((sym) => (
                          <Link
                            key={sym}
                            href={`/predictor?symbol=${encodeURIComponent(sym)}`}
                            className="rounded border border-border bg-muted/30 hover:bg-accent px-1.5 py-0.5 text-[11px] font-mono transition-colors"
                          >
                            {sym}
                          </Link>
                        ))}
                        {extraCount > 0 && (
                          <button
                            type="button"
                            onClick={() => setExpandedSlug(sec.slug)}
                            className="rounded border border-dashed px-2 py-0.5 text-[11px] text-primary hover:bg-primary/10"
                          >
                            +{extraCount} more
                          </button>
                        )}
                        {expandedSlug === sec.slug && !query.trim() && sec.symbols.length > 14 && (
                          <button
                            type="button"
                            onClick={() => setExpandedSlug(null)}
                            className="rounded border border-dashed px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-muted"
                          >
                            Collapse
                          </button>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t">
                        <Button size="sm" variant="default" className="h-7 px-2 text-xs gap-1" onClick={() => jumpWithUniverse(sec.slug, "/recommendations")}>
                          <Radio className="h-3 w-3" /> Signals
                        </Button>
                        <Button size="sm" variant="outline" className="h-7 px-2 text-xs gap-1" onClick={() => jumpWithUniverse(sec.slug, "/predictor")}>
                          <Radar className="h-3 w-3" /> Predict
                        </Button>
                        <Button size="sm" variant="outline" className="h-7 px-2 text-xs gap-1" onClick={() => jumpWithUniverse(sec.slug, "/orderblocks")}>
                          <Layers className="h-3 w-3" /> OB
                        </Button>
                        <Button size="sm" variant="ghost" className="h-7 px-2 text-xs gap-1 ml-auto" onClick={() => downloadSectorCsv(sec)} title="Download .csv">
                          <Download className="h-3 w-3" />
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-7 px-2 text-xs gap-1"
                          disabled={copyingSlug === sec.slug}
                          onClick={() => void copySectorToMyCsv(sec)}
                          title="Copy sector to My CSV"
                        >
                          <CopyPlus className="h-3 w-3" />
                        </Button>
                      </div>
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          )}
        </TabsContent>

        <TabsContent value="swingers" className="mt-0">
          <SwingersScreenerPanel />
        </TabsContent>
      </Tabs>
    </div>
  );
}
