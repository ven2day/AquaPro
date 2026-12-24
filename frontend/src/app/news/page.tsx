"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { getNewsFeed, getNewsSources, saveNewsSources } from "@/lib/api";
import { DhanBrokerHubPanel } from "@/components/dhan/DhanBrokerHubPanel";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Loader2, Newspaper, Rss, ExternalLink, RefreshCw, Settings2, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";

interface Article {
  source: string;
  source_type: string;
  title: string;
  summary: string;
  url: string;
  published_at: string;
}

/** GET /api/news/ (backend/routers/news.py get_news). */
interface NewsFeed {
  articles: Article[];
}

/** One entry of rss_feeds in backend/news_sources.py (see DEFAULT_RSS_FEEDS). */
interface RssFeed {
  name: string;
  url: string;
  enabled: boolean;
}

/** GET /api/news/sources (backend/news_sources.py get_news_sources_config). */
interface NewsSources {
  rss_feeds: Record<string, RssFeed>;
  yf_queries: string[];
}

// Feed links come from third-party RSS sources, so only render real web links;
// a javascript: or data: URL would run in this page when clicked.
function safeExternalUrl(url: string | undefined): string | undefined {
  if (!url) return undefined;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : undefined;
  } catch {
    return undefined;
  }
}

function NewsPageInner() {
  const searchParams = useSearchParams();
  const urlTab = searchParams.get("tab");
  const [articles, setArticles] = useState<Article[]>([]);
  const [loading, setLoading] = useState(true);
  const [newsError, setNewsError] = useState<string | null>(null);
  const [sources, setSources] = useState<NewsSources | null>(null);
  const [sourcesError, setSourcesError] = useState<string | null>(null);
  const [manualTab, setManualTab] = useState<string | null>(null);
  const [trackedUrlTab, setTrackedUrlTab] = useState<string | null>(urlTab);
  if (urlTab !== trackedUrlTab) {
    setTrackedUrlTab(urlTab);
    setManualTab(urlTab === "sentiment" ? "sentiment" : urlTab === "sources" ? "sources" : null);
  }
  const activeTab = manualTab ?? (urlTab === "sentiment" ? "sentiment" : urlTab === "sources" ? "sources" : "feed");
  const setActiveTab = (next: string) => setManualTab(next);
  const [saving, setSaving] = useState(false);
  const [newQuery, setNewQuery] = useState("");

  const loadNews = async (forceRefresh = false) => {
    setLoading(true);
    setNewsError(null);
    try {
      const data = (await getNewsFeed(8, forceRefresh)) as NewsFeed;
      setArticles(data.articles || []);
    } catch (e) {
      setNewsError(errorMessage(e, "Failed to load news"));
      toast.error("Failed to load news");
    } finally {
      setLoading(false);
    }
  };

  const loadSources = async () => {
    try {
      const data = (await getNewsSources()) as NewsSources;
      setSources(data);
    } catch (e) {
      setSourcesError(errorMessage(e, "Failed to load news sources"));
    }
  };

  const retryLoadSources = () => {
    setSourcesError(null);
    loadSources();
  };

  useEffect(() => {
    loadNews();
    loadSources();
  }, []);

  const toggleRssFeed = (key: string) => {
    if (!sources) return;
    const updated = { ...sources.rss_feeds };
    updated[key] = { ...updated[key], enabled: !updated[key].enabled };
    setSources({ ...sources, rss_feeds: updated });
  };

  const [addingFeed, setAddingFeed] = useState(false);
  const [newFeedName, setNewFeedName] = useState("");
  const [newFeedUrl, setNewFeedUrl] = useState("");

  const addRssFeed = () => {
    if (!sources) return;
    const name = newFeedName.trim();
    const url = newFeedUrl.trim();
    if (!name || !url) {
      toast.error("Feed name and URL are required");
      return;
    }
    if (!safeExternalUrl(url)) {
      toast.error("Feed URL must start with http:// or https://");
      return;
    }
    const baseKey = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "feed";
    let key = baseKey;
    let suffix = 2;
    while (sources.rss_feeds[key]) {
      key = `${baseKey}_${suffix}`;
      suffix += 1;
    }
    setSources({
      ...sources,
      rss_feeds: { ...sources.rss_feeds, [key]: { name, url, enabled: true } },
    });
    setNewFeedName("");
    setNewFeedUrl("");
    setAddingFeed(false);
  };

  const removeRssFeed = (key: string) => {
    if (!sources) return;
    const updated = { ...sources.rss_feeds };
    delete updated[key];
    setSources({ ...sources, rss_feeds: updated });
  };

  const addYfQuery = () => {
    if (!sources || !newQuery.trim()) return;
    setSources({
      ...sources,
      yf_queries: [...(sources.yf_queries || []), newQuery.trim()],
    });
    setNewQuery("");
  };

  const removeYfQuery = (i: number) => {
    if (!sources) return;
    const updated = [...(sources.yf_queries || [])];
    updated.splice(i, 1);
    setSources({ ...sources, yf_queries: updated });
  };

  const saveSources = async () => {
    if (!sources) return;
    setSaving(true);
    try {
      await saveNewsSources({ rss_feeds: sources.rss_feeds, yf_queries: sources.yf_queries });
      toast.success("News sources saved");
      void loadNews(true);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="p-2.5 sm:p-3.5 space-y-2.5 max-w-[1720px] mx-auto">
      <div className="rounded-md border border-border/80 bg-card/95 px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 flex-wrap">
          <Newspaper className="h-4 w-4 text-primary shrink-0" />
          <h1 className="text-sm font-bold uppercase tracking-wider font-mono">
            Market News Wire
          </h1>
          <Badge variant="outline" className="text-[10px] font-mono">
            {articles.length} ITEMS
          </Badge>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="h-7 px-2 text-[10px] font-mono uppercase tracking-wide"
          onClick={() => void loadNews(true)}
          disabled={loading}
        >
          {loading ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <RefreshCw className="h-3 w-3 mr-1" />}
          Refresh
        </Button>
      </div>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="feed" className="text-[11px] font-mono uppercase tracking-wide">
            Wire Feed ({articles.length})
          </TabsTrigger>
          <TabsTrigger value="sentiment" className="text-[11px] font-mono uppercase tracking-wide">
            Dhan Sentiment
          </TabsTrigger>
          <TabsTrigger value="sources" className="text-[11px] font-mono uppercase tracking-wide gap-1">
            <Settings2 className="h-3 w-3" /> Sources
          </TabsTrigger>
        </TabsList>

        <TabsContent value="sentiment" className="mt-2">
          <DhanBrokerHubPanel defaultTab="news" />
        </TabsContent>

        {/* News Feed — Dense Hairline Wire */}
        <TabsContent value="feed" className="mt-2">
          {loading ? (
            <div className="py-16 text-center rounded-md border border-border/80 bg-card/95">
              <Loader2 className="h-5 w-5 animate-spin mx-auto text-muted-foreground" />
              <p className="text-[11px] font-mono text-muted-foreground mt-2">Fetching market news wire...</p>
            </div>
          ) : newsError ? (
            <Card>
              <CardContent className="py-10 text-center space-y-3">
                <p className="text-xs font-mono text-rose-500">{newsError}</p>
                <Button variant="outline" size="sm" onClick={() => void loadNews(true)}>
                  <RefreshCw className="h-3 w-3 mr-1" /> Retry
                </Button>
              </CardContent>
            </Card>
          ) : articles.length === 0 ? (
            <Card>
              <CardContent className="py-10 text-center text-xs font-mono text-muted-foreground">
                No news available. Try refreshing or enable more sources.
              </CardContent>
            </Card>
          ) : (
            <div className="rounded-md border border-border/80 bg-card/95 divide-y divide-border/60 overflow-hidden">
              {articles.map((a, i) => {
                const safeHref = safeExternalUrl(a.url);
                const badgeCls =
                  a.source_type === "rss"
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-400 text-[9px] px-1.5 py-0"
                    : a.source_type === "dhan"
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 text-[9px] px-1.5 py-0"
                      : "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-400 text-[9px] px-1.5 py-0";
                return (
                <div key={`${a.url || a.title}-${i}`} className="px-3 py-2 hover:bg-muted/30 transition-colors">
                  <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
                    <div className="flex items-center gap-2 shrink-0 font-mono">
                      <Badge variant="outline" className={badgeCls}>
                        <Rss className="h-2.5 w-2.5 mr-0.5" />
                        {a.source}
                      </Badge>
                    </div>
                    <div className="flex-1 min-w-0 sm:min-w-[240px]">
                      {safeHref ? (
                        <a
                          href={safeHref}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="font-semibold text-xs hover:text-primary transition-colors group inline-flex items-start gap-1 leading-snug"
                        >
                          {a.title}
                          <ExternalLink className="h-3 w-3 opacity-0 group-hover:opacity-100 transition-opacity shrink-0 mt-0.5" />
                        </a>
                      ) : (
                        <span className="font-semibold text-xs leading-snug">{a.title}</span>
                      )}
                      {a.summary && (
                        <p className="text-[11px] text-muted-foreground mt-0.5 line-clamp-2">{a.summary}</p>
                      )}
                    </div>
                    {a.published_at && (
                      <span className="text-[10px] font-mono text-muted-foreground tabular-nums shrink-0">
                        {a.published_at}
                      </span>
                    )}
                  </div>
                </div>
                );
              })}
            </div>
          )}
        </TabsContent>

        {/* Sources */}
        <TabsContent value="sources">
          {!sources && sourcesError ? (
            <div className="py-10 text-center space-y-3">
              <p className="text-sm text-muted-foreground">{sourcesError}</p>
              <Button variant="outline" size="sm" onClick={retryLoadSources}>
                <RefreshCw className="h-3 w-3 mr-1" /> Retry
              </Button>
            </div>
          ) : !sources ? (
            <div className="py-10 text-center"><Loader2 className="h-5 w-5 animate-spin mx-auto" /></div>
          ) : (
            <div className="space-y-4">
              {/* RSS Feeds */}
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-base flex flex-wrap items-center justify-between gap-2">
                    RSS Feeds
                    <Button size="sm" variant="outline" onClick={() => setAddingFeed((v) => !v)}>
                      <Plus className="h-3 w-3 mr-1" /> Add Feed
                    </Button>
                  </CardTitle>
                  <p className="text-xs text-muted-foreground">
                    Indian financial news sources. Toggle to enable/disable. Add your own RSS URLs.
                  </p>
                </CardHeader>
                <CardContent className="space-y-2">
                  {addingFeed && (
                    <div className="flex flex-wrap gap-2 p-3 rounded-lg border bg-muted/30">
                      <Input
                        placeholder="Feed name (e.g. Mint Markets)"
                        value={newFeedName}
                        onChange={(e) => setNewFeedName(e.target.value)}
                        className="h-8 text-xs flex-1 min-w-[160px]"
                      />
                      <Input
                        placeholder="https://example.com/rss"
                        value={newFeedUrl}
                        onChange={(e) => setNewFeedUrl(e.target.value)}
                        className="h-8 text-xs flex-[2] min-w-[220px]"
                      />
                      <Button size="sm" className="h-8 text-xs" onClick={addRssFeed}>
                        Add
                      </Button>
                      <Button size="sm" variant="ghost" className="h-8 text-xs" onClick={() => setAddingFeed(false)}>
                        Cancel
                      </Button>
                    </div>
                  )}
                  {Object.entries(sources.rss_feeds).map(([key, info]) => (
                    <div key={key} className="flex items-center justify-between p-3 rounded-lg border">
                      <div className="flex items-center gap-3 flex-1 min-w-0">
                        <input
                          type="checkbox"
                          checked={info.enabled}
                          onChange={() => toggleRssFeed(key)}
                          aria-label={`Toggle ${info.name} RSS feed`}
                          className="h-4 w-4"
                        />
                        <div className="min-w-0 flex-1">
                          <p className="font-medium text-sm">{info.name}</p>
                          <p className="text-xs text-muted-foreground truncate font-mono">{info.url}</p>
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => removeRssFeed(key)}
                        aria-label={`Remove ${info.name} RSS feed`}
                        className="text-red-600 hover:text-red-700"
                      >
                        <Trash2 className="h-3 w-3" />
                      </Button>
                    </div>
                  ))}
                </CardContent>
              </Card>

              {/* yfinance queries */}
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-base">yfinance Search Queries</CardTitle>
                  <p className="text-xs text-muted-foreground">
                    Queries used to find market news via yfinance. Add Indian-market specific searches here.
                  </p>
                </CardHeader>
                <CardContent className="space-y-2">
                  <div className="flex gap-2">
                    <Input
                      value={newQuery}
                      onChange={(e) => setNewQuery(e.target.value)}
                      placeholder="e.g., NIFTY IT sector outlook"
                      onKeyDown={(e) => e.key === "Enter" && addYfQuery()}
                    />
                    <Button size="sm" onClick={addYfQuery}><Plus className="h-3 w-3 mr-1" /> Add</Button>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {(sources.yf_queries || []).map((q: string, i: number) => (
                      <Badge key={i} variant="outline" className="text-xs">
                        {q}
                        <button
                          type="button"
                          onClick={() => removeYfQuery(i)}
                          aria-label={`Remove query ${q}`}
                          className="ml-2 hover:text-red-600"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </Badge>
                    ))}
                  </div>
                </CardContent>
              </Card>

              <div className="flex justify-end">
                <Button onClick={saveSources} disabled={saving}>
                  {saving ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : null}
                  Save Changes
                </Button>
              </div>
            </div>
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function NewsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-sm text-muted-foreground">Loading Market News...</div>}>
      <NewsPageInner />
    </Suspense>
  );
}
