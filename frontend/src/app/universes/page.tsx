"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { getSectorUniverses } from "@/lib/api";
import { useRecommendationWorkflowStore, useUniverseStore } from "@/lib/store";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SwingersScreenerPanel } from "@/components/universes/SwingersScreenerPanel";
import { toast } from "sonner";
import {
  CopyPlus,
  Download,
  FileSpreadsheet,
  Flame,
  Layers,
  Radar,
  Radio,
  Search,
  Sparkles,
} from "lucide-react";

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

export default function UniversesDirectoryPage() {
  const router = useRouter();
  const workflow = useRecommendationWorkflowStore();
  const { items: universeItems, fetchUniverses, saveCsvUniverse } = useUniverseStore();

  const [payload, setPayload] = useState<SectorsPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [expandedSlug, setExpandedSlug] = useState<string | null>(null);
  const [copyingSlug, setCopyingSlug] = useState<string | null>(null);

  useEffect(() => {
    void fetchUniverses();
    getSectorUniverses()
      .then((res) => setPayload(res as SectorsPayload))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [fetchUniverses]);

  const customLists = useMemo(() => universeItems.filter((u) => u.is_custom), [universeItems]);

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

  const matchedTickers = useMemo(() => {
    const q = query.trim().toUpperCase();
    if (!q || q.length < 2 || !payload?.sectors) return [];
    const hits: Array<{ ticker: string; sector: string; slug: string }> = [];
    for (const sec of payload.sectors) {
      for (const sym of sec.symbols) {
        if (sym.includes(q)) {
          hits.push({ ticker: sym, sector: sec.short_name, slug: sec.slug });
        }
      }
    }
    return hits.slice(0, 24);
  }, [payload, query]);

  const jumpWithUniverse = (slug: string, dest: "/recommendations" | "/predictor" | "/orderblocks" | "/strategies" | "/scanner") => {
    workflow.setUniverse(slug);
    router.push(dest === "/predictor" ? "/predictor?tab=setups" : dest);
  };

  const downloadCsv = (sec: SectorItem) => {
    const blob = new Blob([sec.csv_text], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${sec.slug}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const copySectorToMyCsv = async (sec: SectorItem) => {
    setCopyingSlug(sec.slug);
    try {
      await saveCsvUniverse(`My ${sec.short_name}`, sec.csv_text);
      toast.success(`Saved "My ${sec.short_name}" (${sec.count} stocks) to your editable CSV lists.`);
    } catch {
      toast.error("Failed to copy sector to My CSV");
    } finally {
      setCopyingSlug(null);
    }
  };

  return (
    <div className="p-4 sm:p-6 space-y-5 max-w-[1440px] mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
              <FileSpreadsheet className="h-6 w-6 text-primary" />
              NSE Sector CSVs &amp; Watchlist Universes
            </h1>
            <Badge variant="outline" className="font-mono text-[11px]">
              {payload ? `${payload.total_sectors} Sectors · ${payload.total_symbols} Cash Equities` : "15 Sectors"}
            </Badge>
          </div>
          <p className="text-xs sm:text-sm text-muted-foreground mt-0.5">
            Browse all 619 NSE cash equities organized cleanly by sector. Launch Live Signals, Move Predictor, Strategies, or Order Blocks for any sector in 1 click.
          </p>
        </div>

        {payload?.all_slug && (
          <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={() => jumpWithUniverse(payload.all_slug, "/recommendations")} className="gap-1.5">
              <Radio className="h-3.5 w-3.5" />
              Live Signals (All {payload.total_symbols})
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => jumpWithUniverse(payload.all_slug, "/predictor")}
              className="gap-1.5"
            >
              <Radar className="h-3.5 w-3.5" />
              Predict Setups (All {payload.total_symbols})
            </Button>
          </div>
        )}
      </div>

      <Tabs defaultValue="sectors" className="space-y-4">
        <TabsList>
          <TabsTrigger value="sectors">15 Sector CSVs &amp; Custom Lists</TabsTrigger>
          <TabsTrigger value="swingers" className="gap-1.5">
            <Flame className="h-3.5 w-3.5 text-amber-500" />
            High-Swing Screener
          </TabsTrigger>
        </TabsList>

        <TabsContent value="sectors" className="space-y-5 mt-0">

      {/* Search Bar */}
      <Card>
        <CardContent className="pt-4 pb-4 space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative flex-1 min-w-[240px] max-w-md">
              <Search className="h-4 w-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Find ticker or sector (e.g., DIXON, HAL, Pharma, Banking)..."
                className="pl-9 h-9 text-sm"
              />
            </div>
            {query && (
              <Button variant="ghost" size="sm" onClick={() => setQuery("")}>
                Clear
              </Button>
            )}
          </div>

          {matchedTickers.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs pt-1">
              <span className="text-muted-foreground mr-1">Matched Stocks:</span>
              {matchedTickers.map((hit) => (
                <Link
                  key={`${hit.slug}-${hit.ticker}`}
                  href={`/predictor?symbol=${encodeURIComponent(hit.ticker)}`}
                  className="inline-flex items-center gap-1 rounded-md border bg-muted/40 hover:bg-primary/10 px-2 py-0.5 font-mono"
                >
                  <b>{hit.ticker}</b>
                  <span className="text-muted-foreground text-[10px]">({hit.sector})</span>
                </Link>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Personal Custom CSV Lists */}
      {customLists.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" />
              Your Custom CSV Lists (Merged into NIFTY 100 + My CSV)
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {customLists.map((c) => (
              <div key={c.slug} className="rounded-lg border p-2.5 flex items-center gap-3 text-xs bg-muted/20">
                <div>
                  <div className="font-semibold">{c.label}</div>
                  <div className="text-muted-foreground font-mono">{c.count} symbols</div>
                </div>
                <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => jumpWithUniverse(c.slug, "/recommendations")}>
                  Signals
                </Button>
                <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => jumpWithUniverse(c.slug, "/predictor")}>
                  Predict
                </Button>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {/* 15 Sector Grid */}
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
                    {shownSyms.map((sym) => {
                      const highlighted = query.trim().length >= 2 && sym.includes(query.trim().toUpperCase());
                      return (
                        <Link
                          key={sym}
                          href={`/predictor?symbol=${encodeURIComponent(sym)}`}
                          className={`rounded border px-1.5 py-0.5 text-[11px] font-mono transition-colors ${
                            highlighted
                              ? "border-primary bg-primary/15 text-primary font-semibold"
                              : "border-border bg-muted/30 hover:bg-accent"
                          }`}
                          title={`Predict ${sym} 5D/10D/20D move`}
                        >
                          {sym}
                        </Link>
                      );
                    })}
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
                    <Button
                      size="sm"
                      variant="default"
                      className="h-7 px-2 text-xs gap-1"
                      onClick={() => jumpWithUniverse(sec.slug, "/recommendations")}
                    >
                      <Radio className="h-3 w-3" /> Signals
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 px-2 text-xs gap-1"
                      onClick={() => jumpWithUniverse(sec.slug, "/predictor")}
                    >
                      <Radar className="h-3 w-3" /> Predict
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 px-2 text-xs gap-1"
                      onClick={() => jumpWithUniverse(sec.slug, "/orderblocks")}
                    >
                      <Layers className="h-3 w-3" /> OB
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-xs gap-1 ml-auto"
                      onClick={() => downloadCsv(sec)}
                      title="Download this sector as .csv"
                    >
                      <Download className="h-3 w-3" />
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-xs gap-1"
                      disabled={copyingSlug === sec.slug}
                      onClick={() => void copySectorToMyCsv(sec)}
                      title="Copy sector to your editable My CSV lists"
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
