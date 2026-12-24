"use client";

import { useCallback, useEffect, useState } from "react";
import {
  getLLMSettings,
  saveLLMSettings,
  getProviders,
  getApiKeys,
  saveApiKey,
  deleteApiKey,
  testApiKey,
  getOllamaModels,
} from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import {
  Loader2,
  Cpu,
  Eye,
  EyeOff,
  Trash2,
  RefreshCw,
  CheckCircle2,
  XCircle,
  ExternalLink,
} from "lucide-react";
import { toast } from "sonner";
import { statusColors, splitStatusColor } from "@/lib/status-colors";
import { errorMessage } from "@/lib/utils";

type Provider = {
  name: string;
  requires_key?: boolean;
  key_format?: string | null;
  signup_url?: string;
  note?: string;
  models_deep?: string[];
  models_quick?: string[];
};

type LLMConfig = { llm_provider: string; deep_think_llm: string; quick_think_llm: string };
// GET /api/settings/api-keys → settings_manager.get_api_keys_status(), keyed by provider id.
type ApiKeyStatus = {
  provider: string;
  name: string;
  configured: boolean;
  source: "ui" | "env" | null;
  masked: string | null;
  signup_url: string | null;
  key_format: string | null;
};
// GET /api/settings/ollama/models → routers/settings.list_ollama_models()
type OllamaModelsResponse = { reachable: boolean; models: string[]; count?: number; error?: string };
// POST /api/settings/api-keys/test → settings_manager.test_api_key()
type ApiKeyTestResult = { ok: true; model: string; message: string } | { ok: false; error: string };
type ModelSel = { deep: string; quick: string };
type OllamaState = { reachable: boolean; models: string[]; error?: string; loading: boolean };

export function LLMSettings() {
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [providers, setProviders] = useState<Record<string, Provider>>({});
  const [apiKeys, setApiKeys] = useState<Record<string, ApiKeyStatus>>({});
  const [saved, setSaved] = useState<LLMConfig>({ llm_provider: "", deep_think_llm: "", quick_think_llm: "" });
  const [selected, setSelected] = useState<string>("");
  const [models, setModels] = useState<Record<string, ModelSel>>({});
  const [ollama, setOllama] = useState<OllamaState>({ reachable: false, models: [], loading: false });

  const [keyInput, setKeyInput] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testRes, setTestRes] = useState<{ ok: boolean; msg: string } | null>(null);

  const requiresKey = (id: string) => providers[id]?.requires_key !== false;
  const hasKey = (id: string) => !requiresKey(id) || !!apiKeys[id]?.configured;

  const initModels = (id: string, p: Provider, cfg: LLMConfig): ModelSel => {
    if (id === cfg.llm_provider) return { deep: cfg.deep_think_llm, quick: cfg.quick_think_llm };
    return { deep: p.models_deep?.[0] || "", quick: p.models_quick?.[0] || "" };
  };

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [cfg, provs, keys] = (await Promise.all([getLLMSettings(), getProviders(), getApiKeys()])) as [
        LLMConfig,
        Record<string, Provider>,
        Record<string, ApiKeyStatus>,
      ];
      setSaved(cfg);
      setProviders(provs);
      setApiKeys(keys);
      setSelected(cfg.llm_provider);
      const m: Record<string, ModelSel> = {};
      Object.entries(provs).forEach(([id, p]) => {
        m[id] = initModels(id, p, cfg);
      });
      setModels(m);
    } catch (e) {
      const msg = errorMessage(e, "Failed to load LLM settings");
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const refreshOllama = useCallback(async () => {
    setOllama((o) => ({ ...o, loading: true }));
    try {
      const r = (await getOllamaModels()) as OllamaModelsResponse;
      setOllama({ reachable: !!r.reachable, models: r.models || [], error: r.error, loading: false });
      if (r.reachable && r.models?.length) {
        setModels((m) => {
          const cur = m["ollama"];
          if (cur && r.models.includes(cur.deep) && r.models.includes(cur.quick)) return m;
          return { ...m, ollama: { deep: r.models[0], quick: r.models[0] } };
        });
      }
    } catch {
      setOllama({ reachable: false, models: [], error: "fetch failed", loading: false });
    }
  }, []);

  useEffect(() => {
    if (providers["ollama"]) refreshOllama();
  }, [providers, refreshOllama]);

  const def = saved.llm_provider;
  const cur = providers[selected];
  const isDefault = selected === def;
  const sel = models[selected] || { deep: "", quick: "" };
  const modelsDirty =
    isDefault && (sel.deep !== saved.deep_think_llm || sel.quick !== saved.quick_think_llm);

  const optionsFor = (kind: "deep" | "quick"): string[] => {
    let base: string[];
    if (selected === "ollama" && ollama.reachable && ollama.models.length) base = ollama.models;
    else base = (kind === "deep" ? cur?.models_deep : cur?.models_quick) || [];
    const current = kind === "deep" ? sel.deep : sel.quick;
    return Array.from(new Set([current, ...base].filter(Boolean)));
  };

  const setModel = (kind: "deep" | "quick", val: string) =>
    setModels((m) => ({ ...m, [selected]: { ...m[selected], [kind]: val } }));

  const persist = async (msg: string) => {
    setBusy(true);
    try {
      await saveLLMSettings({
        llm_provider: selected,
        deep_think_llm: sel.deep,
        quick_think_llm: sel.quick,
      });
      setSaved({ llm_provider: selected, deep_think_llm: sel.deep, quick_think_llm: sel.quick });
      toast.success(msg);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save"));
    } finally {
      setBusy(false);
    }
  };

  const selectProvider = (id: string) => {
    setSelected(id);
    setKeyInput("");
    setShowKey(false);
    setTestRes(null);
  };

  const saveKey = async () => {
    if (!keyInput.trim()) return;
    setBusy(true);
    try {
      await saveApiKey(selected, keyInput.trim());
      toast.success(`${cur?.name} API key saved`);
      setKeyInput("");
      setShowKey(false);
      setTestRes(null);
      setApiKeys((await getApiKeys()) as Record<string, ApiKeyStatus>);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save key"));
    } finally {
      setBusy(false);
    }
  };

  const removeKey = async () => {
    if (isDefault) {
      toast.error("Set another provider as default before removing this key.");
      return;
    }
    if (!confirm(`Remove ${cur?.name} API key?`)) return;
    setBusy(true);
    try {
      await deleteApiKey(selected);
      setTestRes(null);
      toast.success("API key removed");
      setApiKeys((await getApiKeys()) as Record<string, ApiKeyStatus>);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to remove key"));
    } finally {
      setBusy(false);
    }
  };

  const runTest = async () => {
    setTesting(true);
    setTestRes(null);
    try {
      const r = (await testApiKey(selected, keyInput.trim() || undefined)) as ApiKeyTestResult;
      setTestRes({ ok: r.ok, msg: r.ok ? r.message : r.error });
      if (r.ok) toast.success(`${cur?.name} works!`);
      else toast.error(`Test failed: ${r.error}`);
    } catch (e) {
      setTestRes({ ok: false, msg: (e as Error).message });
    } finally {
      setTesting(false);
    }
  };

  if (loading) {
    return (
      <Card>
        <CardContent className="py-6 text-center text-muted-foreground text-sm">Loading...</CardContent>
      </Card>
    );
  }

  if (loadError && Object.keys(providers).length === 0) {
    return (
      <Card className="border-rose-500/40">
        <CardContent className="py-6 flex flex-wrap items-center justify-between gap-2 text-xs text-rose-700 dark:text-rose-300">
          <span>{loadError}</span>
          <Button size="sm" variant="outline" onClick={() => void load()}>
            Retry
          </Button>
        </CardContent>
      </Card>
    );
  }

  const keyMeta = apiKeys[selected];

  const providerEntries = Object.entries(providers);
  const singleProvider = providerEntries.length <= 1;

  return (
    <Card className="h-full">
      <CardHeader className="pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base flex items-center gap-2">
            <Cpu className="h-4 w-4 text-primary" />
            Models &amp; Keys
          </CardTitle>
          <div className="flex items-center gap-1.5 text-xs">
            {requiresKey(selected) && keyMeta?.configured && (
              <Badge
                variant="outline"
                className={`${splitStatusColor(statusColors.bullish).bg} ${splitStatusColor(statusColors.bullish).text} ${splitStatusColor(statusColors.bullish).border} text-[10px] px-1.5 py-0 font-mono`}
              >
                {keyMeta.masked} · {keyMeta.source === "ui" ? "UI" : ".env"}
              </Badge>
            )}
            <span className="inline-flex items-center gap-1.5 rounded-md border border-border bg-muted/40 px-2 py-0.5 text-[11px]">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 flex-none" />
              <span className="font-medium">{providers[def]?.name || def}</span>
            </span>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {/* Provider switcher — only rendered when multiple providers are configured */}
        {!singleProvider && (
          <div className="flex flex-wrap gap-2">
            {providerEntries.map(([id, p]) => {
              const isSel = id === selected;
              const local = p.requires_key === false;
              const keyed = local || apiKeys[id]?.configured;
              return (
                <button
                  key={id}
                  onClick={() => selectProvider(id)}
                  className={`flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs transition-colors ${
                    isSel ? "border-primary bg-primary/5 ring-1 ring-primary" : "border-border hover:border-primary/30"
                  }`}
                >
                  <span className="font-semibold">{p.name}</span>
                  {local ? (
                    <Badge variant="outline" className={`${splitStatusColor(statusColors.info).bg} ${splitStatusColor(statusColors.info).text} ${splitStatusColor(statusColors.info).border} text-[9px] px-1.5 py-0`}>Local</Badge>
                  ) : keyed ? (
                    <Badge variant="outline" className={`${splitStatusColor(statusColors.bullish).bg} ${splitStatusColor(statusColors.bullish).text} ${splitStatusColor(statusColors.bullish).border} text-[9px] px-1.5 py-0`}>Key set</Badge>
                  ) : (
                    <Badge variant="outline" className="text-[9px] px-1.5 py-0">No key</Badge>
                  )}
                  {id === def && (
                    <span className="rounded bg-primary px-1 py-0 text-[9px] font-bold uppercase text-primary-foreground">
                      Default
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}

        {/* Selected provider controls */}
        {cur && (
          <div className="space-y-3">
            {(!singleProvider || !isDefault || modelsDirty) && (
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-border/60">
                <span className="text-xs font-semibold text-muted-foreground">
                  {cur.name}
                </span>
                <div className="flex items-center gap-2">
                  {isDefault ? (
                    modelsDirty && (
                      <Button size="sm" className="h-7 text-xs" onClick={() => persist("Models updated")} disabled={busy}>
                        {busy && <Loader2 className="h-3 w-3 animate-spin mr-1" />}
                        Save models
                      </Button>
                    )
                  ) : (
                    <Button
                      size="sm"
                      className="h-7 text-xs"
                      onClick={() => persist(`${cur.name} is now your default`)}
                      disabled={!hasKey(selected) || busy}
                      title={hasKey(selected) ? "" : "Add a key first"}
                    >
                      {busy && <Loader2 className="h-3 w-3 animate-spin mr-1" />}
                      Set as default
                    </Button>
                  )}
                </div>
              </div>
            )}

            {/* Key entry (cloud) or local note (Ollama) */}
            {requiresKey(selected) ? (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <label className="text-[11px] font-medium text-muted-foreground">
                    API Key <span className="opacity-70">(stored in SQLite, overrides .env)</span>
                  </label>
                  {cur.signup_url && !hasKey(selected) && (
                    <a href={cur.signup_url} target="_blank" rel="noopener noreferrer" className="text-[11px] text-primary hover:underline flex items-center gap-1">
                      Get key <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
                <div className="flex flex-wrap gap-2 items-center">
                  <div className="relative flex-1 min-w-[180px]">
                    <Input
                      type={showKey ? "text" : "password"}
                      placeholder={cur.key_format || "Enter API key..."}
                      value={keyInput}
                      onChange={(e) => {
                        setKeyInput(e.target.value);
                        setTestRes(null);
                      }}
                      className="h-8 pr-9 text-xs font-sans"
                    />
                    <button
                      type="button"
                      onClick={() => setShowKey((s) => !s)}
                      aria-label={showKey ? "Hide API key" : "Show API key"}
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                    >
                      {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                    </button>
                  </div>
                  <Button size="sm" className="h-8 text-xs" onClick={saveKey} disabled={!keyInput.trim() || busy}>
                    {hasKey(selected) ? "Update" : "Save key"}
                  </Button>
                  <Button size="sm" className="h-8 text-xs" variant="outline" onClick={runTest} disabled={testing || (!hasKey(selected) && !keyInput.trim())}>
                    {testing ? <Loader2 className="h-3 w-3 animate-spin" /> : "Test"}
                  </Button>
                  {keyMeta?.configured && keyMeta?.source === "ui" && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={removeKey}
                      disabled={busy || isDefault}
                      title={isDefault ? "Set another provider as default before removing this key" : "Remove UI API key"}
                      aria-label="Remove API key"
                      className="h-8 px-2 text-red-600 hover:text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  )}
                </div>
                {testRes && (
                  <div className={`text-[11px] flex items-start gap-1 ${testRes.ok ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}`}>
                    {testRes.ok ? <CheckCircle2 className="h-3 w-3 mt-0.5 flex-shrink-0" /> : <XCircle className="h-3 w-3 mt-0.5 flex-shrink-0" />}
                    <span>{testRes.msg}</span>
                  </div>
                )}
              </div>
            ) : (
              <div className="flex items-center justify-between gap-2 flex-wrap rounded-md border border-border/70 bg-background/60 px-3 py-2 text-xs">
                <div className="flex items-center gap-2 flex-wrap">
                  <span>Local model runner (no key, $0 cost)</span>
                  {ollama.loading ? (
                    <Badge variant="outline" className="text-[11px]"><Loader2 className="h-3 w-3 animate-spin mr-1" /> checking…</Badge>
                  ) : ollama.reachable ? (
                    <Badge variant="outline" className={`${splitStatusColor(statusColors.bullish).bg} ${splitStatusColor(statusColors.bullish).text} ${splitStatusColor(statusColors.bullish).border} text-[11px]`}>✓ Running · {ollama.models.length} models</Badge>
                  ) : (
                    <Badge variant="outline" className={`${splitStatusColor(statusColors.bearish).bg} ${splitStatusColor(statusColors.bearish).text} ${splitStatusColor(statusColors.bearish).border} text-[11px]`}>✗ Offline (<code className="font-mono ml-1">ollama serve</code>)</Badge>
                  )}
                </div>
                <Button size="sm" variant="outline" className="h-7 text-xs" onClick={refreshOllama} disabled={ollama.loading}>
                  <RefreshCw className={`h-3 w-3 ${ollama.loading ? "animate-spin" : ""}`} />
                </Button>
              </div>
            )}

            {/* Model selectors */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="text-[11px] font-medium text-muted-foreground mb-1 block">
                  Deep Think <span className="opacity-70">(synthesis + PM)</span>
                </label>
                <select
                  aria-label="Deep Think model"
                  value={sel.deep}
                  onChange={(e) => setModel("deep", e.target.value)}
                  className="w-full h-8 px-2.5 rounded-md border border-border bg-background text-xs"
                >
                  {optionsFor("deep").map((m) => (
                    <option key={m} value={m}>{m}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="text-[11px] font-medium text-muted-foreground mb-1 block">
                  Quick Think <span className="opacity-70">(analysts + debates)</span>
                </label>
                <select
                  aria-label="Quick Think model"
                  value={sel.quick}
                  onChange={(e) => setModel("quick", e.target.value)}
                  className="w-full h-8 px-2.5 rounded-md border border-border bg-background text-xs"
                >
                  {optionsFor("quick").map((m) => (
                    <option key={m} value={m}>{m}</option>
                  ))}
                </select>
              </div>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
