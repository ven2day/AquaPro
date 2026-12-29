/** Shared deep-link builder for ChartDesk (/cview/) powered by live DhanHQ v2 data. */

const INDEX_ALIASES: Record<string, string> = {
  NIFTY: "^NSEI",
  "NIFTY 50": "^NSEI",
  NIFTY50: "^NSEI",
  "^NSEI": "^NSEI",
  BANKNIFTY: "^NSEBANK",
  "NIFTY BANK": "^NSEBANK",
  "^NSEBANK": "^NSEBANK",
  SENSEX: "^BSESN",
  "^BSESN": "^BSESN",
};

const INTERVAL_MAP: Record<string, string> = {
  "1m": "1m",
  "5m": "5m",
  "15m": "15m",
  "30m": "30m",
  "1h": "1h",
  "2h": "1h",
  "4h": "1h",
  "1d": "1d",
  "1w": "1wk",
  "1wk": "1wk",
  "1mo": "1mo",
};

export function toCviewSymbol(raw?: string | null): string {
  const s = (raw || "").trim().toUpperCase();
  if (!s) return "";
  if (INDEX_ALIASES[s]) return INDEX_ALIASES[s];
  if (s.startsWith("^") || s.includes(".") || s.includes("=") || s.endsWith("-USD")) {
    return s;
  }
  const clean = s.replace(/-(EQ|BE|BZ)$/i, "");
  return `${clean}.NS`;
}

export function cviewUrl(symbol?: string | null, interval?: string | null): string {
  const qs = new URLSearchParams();
  const sym = toCviewSymbol(symbol);
  if (sym) qs.set("symbol", sym);
  const iv = interval ? INTERVAL_MAP[interval.trim().toLowerCase()] : undefined;
  if (iv) qs.set("interval", iv);
  const suffix = qs.toString();
  return `/cview/${suffix ? `?${suffix}` : ""}`;
}
