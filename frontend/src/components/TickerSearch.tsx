"use client";

import { useState, useEffect, useRef, useId } from "react";
import { searchStocks } from "@/lib/api";
import { Input } from "@/components/ui/input";

interface Props {
  value: string;
  onChange: (ticker: string) => void;
  onSelect?: (ticker: string) => void;
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  id?: string;
  ariaLabel?: string;
}

interface StockResult {
  ticker: string;
  name: string;
  symbol: string;
}

export function TickerSearch({
  value,
  onChange,
  onSelect,
  placeholder,
  disabled,
  className,
  id,
  ariaLabel,
}: Props) {
  const [query, setQuery] = useState(value);
  const [results, setResults] = useState<StockResult[]>([]);
  const [showDropdown, setShowDropdown] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const wrapperRef = useRef<HTMLDivElement>(null);
  const listboxId = useId();

  useEffect(() => {
    setQuery(value);
  }, [value]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) {
        setShowDropdown(false);
        setActiveIndex(-1);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, []);

  const handleInputChange = (val: string) => {
    setQuery(val);
    onChange(val);
    setActiveIndex(-1);

    if (debounceRef.current) clearTimeout(debounceRef.current);

    if (val.trim().length < 1) {
      setResults([]);
      setShowDropdown(false);
      return;
    }

    debounceRef.current = setTimeout(async () => {
      try {
        // GET /api/market-data/search returns a list of {ticker, name, symbol, score}.
        const data = (await searchStocks(val.trim())) as StockResult[];
        setResults(data);
        setShowDropdown(data.length > 0);
      } catch {
        setResults([]);
        setShowDropdown(false);
      }
    }, 200);
  };

  const handleSelect = (ticker: string) => {
    setQuery(ticker);
    onChange(ticker);
    onSelect?.(ticker);
    setShowDropdown(false);
    setActiveIndex(-1);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (!showDropdown || results.length === 0) return;

    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % results.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((prev) => (prev <= 0 ? results.length - 1 : prev - 1));
    } else if (e.key === "Enter" && activeIndex >= 0) {
      e.preventDefault();
      handleSelect(results[activeIndex].ticker);
    } else if (e.key === "Escape") {
      e.preventDefault();
      setShowDropdown(false);
      setActiveIndex(-1);
    }
  };

  const activeOptionId =
    showDropdown && activeIndex >= 0 && results[activeIndex]
      ? `${listboxId}-opt-${results[activeIndex].ticker}`
      : undefined;

  return (
    <div ref={wrapperRef} className="relative">
      <Input
        id={id}
        role="combobox"
        aria-label={ariaLabel || placeholder || "Search stock ticker"}
        aria-expanded={showDropdown && results.length > 0}
        aria-controls={listboxId}
        aria-activedescendant={activeOptionId}
        aria-autocomplete="list"
        value={query}
        onChange={(e) => handleInputChange(e.target.value)}
        onFocus={() => results.length > 0 && setShowDropdown(true)}
        onKeyDown={handleKeyDown}
        placeholder={placeholder || "Search stock (e.g., Infosys, RELIANCE)"}
        disabled={disabled}
        className={`font-sans ${className || ""}`}
      />
      {showDropdown && results.length > 0 && (
        <div
          id={listboxId}
          role="listbox"
          aria-label="Matching stocks"
          className="absolute z-50 w-full min-w-[260px] sm:min-w-[300px] mt-1 bg-popover border border-border rounded-lg shadow-lg max-h-72 overflow-auto"
        >
          {results.map((r, idx) => {
            const isSelected = idx === activeIndex;
            return (
              <button
                key={r.ticker}
                id={`${listboxId}-opt-${r.ticker}`}
                type="button"
                role="option"
                aria-selected={isSelected}
                onClick={() => handleSelect(r.ticker)}
                className={`w-full text-left px-3 py-2 flex items-center justify-between gap-3 text-sm transition-colors ${
                  isSelected ? "bg-accent text-accent-foreground" : "hover:bg-muted"
                }`}
              >
                <span className="min-w-0 truncate">
                  <span className="font-sans font-semibold">{r.ticker}</span>
                  <span className="text-muted-foreground ml-2">{r.name}</span>
                </span>
                <span className="text-xs text-muted-foreground flex-none font-mono">{r.symbol}</span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
