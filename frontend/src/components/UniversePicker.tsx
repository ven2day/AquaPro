"use client";

import { useEffect, useRef, useState } from "react";
import { useUniverseStore, type UniverseOption } from "@/lib/store";
import { validateCustomUniverseCsv } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  Pencil,
  Plus,
  Trash2,
  Upload,
} from "lucide-react";

interface CsvValidationResult {
  symbols: string[];
  count: number;
  valid_count: number;
  invalid: string[];
}

interface UniversePickerProps {
  value: string;
  onChange: (slug: string) => void;
  variant?: "buttons" | "select";
  disabled?: boolean;
  className?: string;
  showUploadButton?: boolean;
  compact?: boolean;
}

export function UniversePicker({
  value,
  onChange,
  variant = "buttons",
  disabled = false,
  className = "",
  showUploadButton = true,
  compact = false,
}: UniversePickerProps) {
  const { items, loaded, fetchUniverses, saveCsvUniverse, removeCustomUniverse } = useUniverseStore();
  const [modalOpen, setModalOpen] = useState(false);
  const [editingSlug, setEditingSlug] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [csvText, setCsvText] = useState("");
  const [saving, setSaving] = useState(false);
  const [validating, setValidating] = useState(false);
  const [validation, setValidation] = useState<CsvValidationResult | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void fetchUniverses();
  }, [fetchUniverses]);

  useEffect(() => {
    if (loaded && items.length > 0 && value && !items.some((u) => u.slug === value)) {
      const fallback = items.some((u) => u.slug === "nifty100_plus_csv")
        ? "nifty100_plus_csv"
        : items[0].slug;
      onChange(fallback);
    }
  }, [loaded, items, value, onChange]);

  const customItems = items.filter((u) => u.is_custom);
  const sectorItems = items.filter((u) => u.is_sector && u.slug !== "all_csv_sectors");
  const coreItems = items.filter((u) => !u.is_sector && !u.is_custom);
  const activeItem = items.find((u) => u.slug === value);
  const activeIsSector = Boolean(activeItem?.is_sector && activeItem?.slug !== "all_csv_sectors");
  const effectiveValue = value === "all_csv_sectors" && items.some((u) => u.slug === "unified") ? "unified" : value;

  const runValidation = async (textToCheck: string) => {
    if (!textToCheck.trim()) {
      setValidation(null);
      return;
    }
    setValidating(true);
    try {
      const res = (await validateCustomUniverseCsv(textToCheck)) as CsvValidationResult;
      setValidation(res);
    } catch {
      /* ignore transient validation error */
    } finally {
      setValidating(false);
    }
  };

  const openNewModal = () => {
    setEditingSlug(null);
    setName("");
    setCsvText("");
    setValidation(null);
    setModalOpen(true);
  };

  const openEditModal = (item: UniverseOption) => {
    const initialText = (item.symbols && item.symbols.length > 0 ? item.symbols : item.sample || []).join("\n");
    setEditingSlug(item.slug);
    setName(item.label);
    setCsvText(initialText);
    setValidation(null);
    setModalOpen(true);
    void runValidation(initialText);
  };

  const handleFilePick = async (file: File | undefined) => {
    if (!file) return;
    try {
      const content = await file.text();
      setCsvText(content);
      if (!name.trim()) {
        const cleanBase = file.name.replace(/\.(csv|txt)$/i, "").replace(/[_-]+/g, " ").trim();
        if (cleanBase) setName(cleanBase);
      }
      void runValidation(content);
    } catch {
      toast.error("Unable to read selected CSV file");
    }
  };

  const handleRemoveInvalid = () => {
    if (!validation || validation.invalid.length === 0) return;
    const badSet = new Set(validation.invalid);
    const kept = validation.symbols.filter((s) => !badSet.has(s));
    const nextText = kept.join("\n");
    setCsvText(nextText);
    setValidation({
      symbols: kept,
      count: kept.length,
      valid_count: kept.length,
      invalid: [],
    });
    toast.success(`Removed ${badSet.size} invalid ticker(s) from editor`);
  };

  const handleDownloadCsv = () => {
    if (!csvText.trim()) return;
    const lines = (validation?.symbols && validation.symbols.length > 0
      ? validation.symbols
      : csvText.split(/[\r\n,;]+/).map((s) => s.trim()).filter(Boolean));
    const body = ["Symbol", ...lines].join("\n");
    const blob = new Blob([body], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(editingSlug || name || "custom_universe").replace(/[^a-z0-9_-]+/gi, "_")}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleSave = async (switchMode: "combined" | "custom" = "combined") => {
    if (!csvText.trim()) {
      toast.error("Upload a CSV file or paste ticker symbols first");
      return;
    }
    setSaving(true);
    try {
      const created = await saveCsvUniverse(name.trim() || "My CSV Universe", csvText, editingSlug || undefined);
      const targetSlug = switchMode === "custom" ? created.slug : "nifty100_plus_csv";
      toast.success(`Saved "${created.label}" (${created.count} symbols)`, {
        description:
          targetSlug === "nifty100_plus_csv"
            ? "Merged into NIFTY 100 + My CSV across Live Mode, Strategies & Simulation."
            : `Switched active universe to "${created.label}".`,
      });
      onChange(targetSlug);
      setModalOpen(false);
      setEditingSlug(null);
      setName("");
      setCsvText("");
      setValidation(null);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to parse CSV universe"));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (slug: string, label: string) => {
    try {
      await removeCustomUniverse(slug);
      toast.success(`Removed "${label}"`);
      if (editingSlug === slug) {
        setEditingSlug(null);
        setName("");
        setCsvText("");
        setValidation(null);
      }
      if (value === slug) onChange("nifty100_plus_csv");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to delete universe"));
    }
  };

  return (
    <>
      {variant === "select" ? (
        <div className={`inline-flex items-center gap-1 ${className}`}>
          <select
            aria-label="Stock Universe"
            value={effectiveValue}
            onChange={(e) => onChange(e.target.value)}
            disabled={disabled}
            className={
              compact
                ? "h-7 rounded-md border border-input bg-background px-2 text-xs text-foreground max-w-[140px] xl:max-w-[175px] truncate"
                : "h-7 rounded border border-input bg-background px-2 text-xs text-foreground max-w-[235px]"
            }
          >
            <optgroup label="Unified & Core Scopes">
              {coreItems.map((u) => (
                <option key={u.slug} value={u.slug}>
                  {u.label} ({u.count})
                </option>
              ))}
            </optgroup>
            {customItems.length > 0 && (
              <optgroup label="My Custom CSVs">
                {customItems.map((u) => (
                  <option key={u.slug} value={u.slug}>
                    {u.label} ({u.count})
                  </option>
                ))}
              </optgroup>
            )}
            {sectorItems.length > 0 && (
              <optgroup label="NSE Sectors (15)">
                {sectorItems.map((u) => (
                  <option key={u.slug} value={u.slug}>
                    {u.label} ({u.count})
                  </option>
                ))}
              </optgroup>
            )}
          </select>
          {showUploadButton &&
            (compact ? (
              <Button
                type="button"
                variant="outline"
                size="icon-sm"
                className="h-7 w-7 shrink-0"
                onClick={() =>
                  activeItem?.is_custom ? openEditModal(activeItem) : openNewModal()
                }
                disabled={disabled}
                aria-label="Manage or upload custom CSV stock list"
                title={
                  activeItem?.is_custom
                    ? `Edit "${activeItem.label}" or upload CSV`
                    : "Manage or upload custom CSV stock list"
                }
              >
                <FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            ) : (
              <>
                {(activeItem?.is_custom || (activeItem?.is_combined && customItems.length > 0)) && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 px-2 text-xs gap-1"
                    onClick={() => openEditModal(activeItem?.is_custom ? activeItem : customItems[0])}
                    disabled={disabled}
                    title="Edit your saved CSV stock list"
                  >
                    <Pencil className="h-3 w-3" />
                    Edit CSV
                  </Button>
                )}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-xs gap-1"
                  onClick={openNewModal}
                  disabled={disabled}
                  title="Add or upload custom CSV stock list"
                >
                  <Plus className="h-3 w-3" />
                  CSV
                </Button>
              </>
            ))}
        </div>
      ) : (
        <div className={`flex flex-wrap gap-1.5 items-center ${className}`}>
          <div className="inline-flex flex-wrap items-center rounded-lg border border-border bg-muted/35 p-0.5 gap-0.5">
            {coreItems.map((u) => {
              const shortLabel =
                u.slug === "unified"
                  ? "Unified (All)"
                  : u.slug === "nifty100_plus_csv"
                    ? "NIFTY 100 + CSV"
                    : u.label;
              const isActive = effectiveValue === u.slug;
              return (
                <button
                  key={u.slug}
                  type="button"
                  onClick={() => onChange(u.slug)}
                  disabled={disabled}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                    isActive
                      ? "bg-primary text-primary-foreground shadow-xs"
                      : "text-foreground/80 hover:text-foreground hover:bg-background/70"
                  }`}
                >
                  <span>{shortLabel}</span>
                  <span
                    className={`text-[10px] font-mono ${
                      isActive ? "text-primary-foreground/80" : "text-muted-foreground"
                    }`}
                  >
                    {u.count}
                  </span>
                </button>
              );
            })}
          </div>
          {customItems.map((u) => (
            <Button
              key={u.slug}
              type="button"
              variant={effectiveValue === u.slug ? "default" : "outline"}
              size="sm"
              className="h-8 text-xs"
              onClick={() => onChange(u.slug)}
              disabled={disabled}
            >
              {u.label}
              <Badge variant="secondary" className="ml-1.5 h-4 px-1 text-[10px]">
                {u.count}
              </Badge>
            </Button>
          ))}
          {sectorItems.length > 0 && (
            <select
              aria-label="Sector Filter"
              value={activeIsSector ? value : ""}
              onChange={(e) => {
                if (e.target.value) onChange(e.target.value);
              }}
              disabled={disabled}
              className={`h-8 rounded-md border px-2.5 text-xs font-medium transition-colors max-w-[190px] ${
                activeIsSector
                  ? "border-primary bg-primary text-primary-foreground shadow-xs"
                  : "border-input bg-background text-foreground hover:bg-accent/40"
              }`}
              title="Filter by a single NSE Sector (15 sectors)"
            >
              <option value="" disabled className="bg-background text-foreground">
                By Sector (15)…
              </option>
              {sectorItems.map((sec) => (
                <option key={sec.slug} value={sec.slug} className="bg-background text-foreground">
                  {sec.short_name || sec.label} ({sec.count})
                </option>
              ))}
            </select>
          )}
          {showUploadButton && (
            <>
              {(activeItem?.is_custom || ((activeItem?.is_combined || activeItem?.is_master) && customItems.length > 0)) && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => openEditModal(activeItem?.is_custom ? activeItem : customItems[0])}
                  disabled={disabled}
                  className="h-8 text-xs gap-1"
                  title="Edit symbols in your saved CSV list"
                >
                  <Pencil className="h-3 w-3" />
                  Edit CSV
                </Button>
              )}
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={openNewModal}
                disabled={disabled}
                className="h-8 text-xs gap-1 border-dashed"
                title="Import or paste your own stock list from a CSV file"
              >
                <Upload className="h-3 w-3" />
                + CSV
              </Button>
            </>
          )}
        </div>
      )}

      <Dialog open={modalOpen} onOpenChange={setModalOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <FileSpreadsheet className="h-4 w-4 text-primary" />
              {editingSlug ? `Edit Custom Universe: ${name || editingSlug}` : "Custom CSV Stock Universe"}
            </DialogTitle>
            <DialogDescription>
              Edit symbol names directly below, check them against DhanHQ NSE instruments, or upload/download a CSV file.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-3 text-sm">
            <div>
              <label className="text-xs text-muted-foreground block mb-1">Universe Name</label>
              <Input
                placeholder="e.g., My Swing Stocks"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>

            <div>
              <div className="flex flex-wrap items-center justify-between gap-1.5 mb-1">
                <label className="text-xs text-muted-foreground">Upload .CSV or Edit Tickers (one per line or CSV)</label>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv,.txt,text/csv,text/plain"
                  className="hidden"
                  onChange={(e) => void handleFilePick(e.target.files?.[0])}
                />
                <div className="flex items-center gap-1">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-7 text-xs gap-1"
                    onClick={() => void runValidation(csvText)}
                    disabled={validating || !csvText.trim()}
                    title="Verify ticker names against DhanHQ NSE instrument list"
                  >
                    <CheckCircle2 className="h-3 w-3" />
                    {validating ? "Checking…" : "Check Symbols"}
                  </Button>
                  {csvText.trim() && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="h-7 text-xs gap-1"
                      onClick={handleDownloadCsv}
                      title="Download symbol list as .csv"
                    >
                      <Download className="h-3 w-3" />
                      .CSV
                    </Button>
                  )}
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-7 text-xs gap-1"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <Upload className="h-3 w-3" />
                    Choose File
                  </Button>
                </div>
              </div>
              <textarea
                rows={6}
                placeholder={"Symbol,Company\nRELIANCE,Reliance Industries\nTCS,Tata Consultancy\nHDFCBANK,HDFC Bank\n\nOr paste: RELIANCE, TCS, INFY, HCLTECH"}
                value={csvText}
                onChange={(e) => {
                  setCsvText(e.target.value);
                  setValidation(null);
                }}
                className="w-full rounded-md border border-input bg-background px-3 py-2 text-xs font-mono focus-visible:outline-2 focus-visible:outline-ring"
              />

              {validation && validation.count > 0 && (
                <div className="mt-2 rounded-md border border-border bg-muted/30 p-2 text-xs space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 font-medium">
                      {validation.invalid.length === 0 ? (
                        <>
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                          <span>All {validation.valid_count} symbols valid in DhanHQ</span>
                        </>
                      ) : (
                        <>
                          <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
                          <span>
                            {validation.valid_count}/{validation.count} matched DhanHQ ·{" "}
                            <strong className="text-red-400">{validation.invalid.length} unrecognized</strong>
                          </span>
                        </>
                      )}
                    </span>
                    {validation.invalid.length > 0 && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-6 px-2 text-[11px] text-red-400 border-red-500/40"
                        onClick={handleRemoveInvalid}
                      >
                        Remove {validation.invalid.length} Invalid
                      </Button>
                    )}
                  </div>
                  {validation.invalid.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {validation.invalid.slice(0, 20).map((bad) => (
                        <Badge
                          key={bad}
                          variant="outline"
                          className="text-[10px] border-red-500/40 text-red-400 bg-red-950/20"
                        >
                          {bad}
                        </Badge>
                      ))}
                      {validation.invalid.length > 20 && (
                        <span className="text-[11px] text-muted-foreground">
                          +{validation.invalid.length - 20} more
                        </span>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            {customItems.length > 0 && (
              <div className="pt-2 border-t border-border space-y-1.5">
                <p className="text-xs font-medium text-muted-foreground">Saved Custom Universes (click pencil to edit)</p>
                <div className="flex flex-wrap gap-1.5">
                  {customItems.map((c) => (
                    <div
                      key={c.slug}
                      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs ${
                        editingSlug === c.slug
                          ? "border-primary bg-primary/10"
                          : "border-border bg-muted/40"
                      }`}
                    >
                      <button
                        type="button"
                        className="font-medium hover:underline"
                        onClick={() => {
                          onChange(c.slug);
                          setModalOpen(false);
                        }}
                      >
                        {c.label} ({c.count})
                      </button>
                      <button
                        type="button"
                        aria-label={`Edit ${c.label}`}
                        title={`Edit symbols in ${c.label}`}
                        className="text-muted-foreground hover:text-foreground"
                        onClick={() => openEditModal(c)}
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Delete ${c.label}`}
                        className="text-muted-foreground hover:text-destructive"
                        onClick={() => void handleDelete(c.slug, c.label)}
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="flex flex-wrap justify-end gap-2 pt-2">
              {editingSlug && (
                <Button type="button" variant="ghost" size="sm" onClick={openNewModal}>
                  New Empty
                </Button>
              )}
              <Button type="button" variant="outline" size="sm" onClick={() => setModalOpen(false)}>
                Cancel
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void handleSave("custom")}
                disabled={saving}
              >
                Save &amp; View CSV Only
              </Button>
              <Button type="button" size="sm" onClick={() => void handleSave("combined")} disabled={saving}>
                {saving ? "Saving…" : "Save & Merge with NIFTY 100"}
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
