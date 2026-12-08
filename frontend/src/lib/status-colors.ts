/** Shared StockSahi-aligned semantic color tokens with light + dark variants */

export const statusColors = {
  surfaceInset: "bg-secondary/50 dark:bg-card/60",
  surfacePanel: "!bg-card",
  surfaceInsetLight: "bg-secondary/30 dark:bg-card/40",
  neutral:
    "!bg-secondary text-secondary-foreground border-border dark:!bg-muted dark:text-muted-foreground dark:border-border",
  bullish:
    "!bg-emerald-50 text-emerald-700 border-emerald-200 dark:!bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-800/80",
  bearish:
    "!bg-rose-50 text-rose-700 border-rose-200 dark:!bg-rose-950/50 dark:text-rose-300 dark:border-rose-800/80",
  caution:
    "!bg-amber-50 text-amber-700 border-amber-200 dark:!bg-amber-950/50 dark:text-amber-300 dark:border-amber-800/80",
  info:
    "!bg-sky-50 text-sky-700 border-sky-200 dark:!bg-sky-950/50 dark:text-sky-300 dark:border-sky-800/80",
  purple:
    "!bg-violet-50 text-violet-700 border-violet-200 dark:!bg-violet-950/50 dark:text-violet-300 dark:border-violet-800/80",
  orange:
    "!bg-orange-50 text-orange-700 border-orange-200 dark:!bg-orange-950/50 dark:text-orange-300 dark:border-orange-800/80",
  amber:
    "!bg-amber-50 text-amber-700 border-amber-200 dark:!bg-amber-950/50 dark:text-amber-300 dark:border-amber-800/80",
  teal:
    "!bg-teal-50 text-teal-700 border-teal-200 dark:!bg-teal-950/50 dark:text-teal-300 dark:border-teal-800/80",
  indigo:
    "!bg-indigo-50 text-indigo-700 border-indigo-200 dark:!bg-indigo-950/50 dark:text-indigo-300 dark:border-indigo-800/80",
} as const;

export type StatusColorKey = keyof typeof statusColors;

/** Split a combined token into bg, text, and border classes */
export function splitStatusColor(token: string): { bg: string; text: string; border: string } {
  const parts = token.split(" ");
  return {
    bg: parts.filter((p) => p.includes("bg-")).join(" "),
    text: parts.filter((p) => p.startsWith("text-") || p.includes(":text-")).join(" "),
    border: parts.filter((p) => p.startsWith("border-") || p.includes(":border-")).join(" "),
  };
}

export function pnlPanel(positive: boolean): string {
  return positive ? statusColors.bullish : statusColors.bearish;
}

export function pnlText(positive: boolean): string {
  return positive
    ? "text-emerald-600 dark:text-emerald-400"
    : "text-rose-600 dark:text-rose-400";
}

export function iconBadge(color: StatusColorKey): string {
  const map: Record<StatusColorKey, string> = {
    surfaceInset: "text-muted-foreground bg-muted",
    surfacePanel: "text-foreground bg-card",
    surfaceInsetLight: "text-muted-foreground bg-muted/50",
    neutral: "text-muted-foreground bg-secondary dark:bg-muted",
    bullish: "text-emerald-600 bg-emerald-50 dark:text-emerald-400 dark:bg-emerald-950/40",
    bearish: "text-rose-600 bg-rose-50 dark:text-rose-400 dark:bg-rose-950/40",
    caution: "text-amber-600 bg-amber-50 dark:text-amber-400 dark:bg-amber-950/40",
    info: "text-sky-600 bg-sky-50 dark:text-sky-400 dark:bg-sky-950/40",
    purple: "text-violet-600 bg-violet-50 dark:text-violet-400 dark:bg-violet-950/40",
    orange: "text-orange-600 bg-orange-50 dark:text-orange-400 dark:bg-orange-950/40",
    amber: "text-amber-600 bg-amber-50 dark:text-amber-400 dark:bg-amber-950/40",
    teal: "text-teal-600 bg-teal-50 dark:text-teal-400 dark:bg-teal-950/40",
    indigo: "text-indigo-600 bg-indigo-50 dark:text-indigo-400 dark:bg-indigo-950/40",
  };
  return map[color];
}

export function cautionSubtle(): string {
  return "border-amber-200 !bg-amber-50/40 dark:border-amber-800/80 dark:!bg-amber-950/30";
}

export function infoSubtle(): string {
  return "border-emerald-200/70 bg-emerald-50/30 dark:border-emerald-800/60 dark:bg-emerald-950/20";
}

export function infoBorder(): string {
  return "border-emerald-200 dark:border-emerald-800/70";
}

export function sectorHeatmapColor(returnPct: number): { bg: string; text: string; border: string } {
  if (returnPct >= 8) return { bg: "bg-emerald-600", text: "text-white", border: "border-emerald-700" };
  if (returnPct >= 5) return { bg: "bg-emerald-500", text: "text-white", border: "border-emerald-600" };
  if (returnPct >= 2) {
    return {
      bg: "bg-emerald-200 dark:bg-emerald-800/80",
      text: "text-emerald-950 dark:text-emerald-100",
      border: "border-emerald-300 dark:border-emerald-700",
    };
  }
  if (returnPct >= 0) return splitStatusColor(statusColors.bullish);
  if (returnPct >= -2) return splitStatusColor(statusColors.bearish);
  if (returnPct >= -5) {
    return {
      bg: "bg-rose-200 dark:bg-rose-800/80",
      text: "text-rose-950 dark:text-rose-100",
      border: "border-rose-300 dark:border-rose-700",
    };
  }
  if (returnPct >= -8) return { bg: "bg-rose-500", text: "text-white", border: "border-rose-600" };
  return { bg: "bg-rose-600", text: "text-white", border: "border-rose-700" };
}

export function confidenceBadge(probability: number): string {
  if (probability >= 70) {
    return "bg-emerald-100 text-emerald-800 border-emerald-300 dark:bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-800";
  }
  if (probability >= 60) {
    const c = splitStatusColor(statusColors.caution);
    return `${c.bg} ${c.text} ${c.border}`;
  }
  const n = splitStatusColor(statusColors.neutral);
  return `${n.bg} ${n.text} ${n.border}`;
}

export function directionBg(direction: string): string {
  const d = String(direction || "").toUpperCase();
  if (d === "BULLISH" || d === "BUY" || d === "LONG" || d === "STRONG_BUY" || d === "STRONG BUY") {
    return "text-emerald-700 bg-emerald-50 dark:text-emerald-300 dark:bg-emerald-950/40";
  }
  if (d === "BEARISH" || d === "SELL" || d === "SHORT" || d === "STRONG_SELL" || d === "STRONG SELL") {
    return "text-rose-700 bg-rose-50 dark:text-rose-300 dark:bg-rose-950/40";
  }
  return "text-muted-foreground bg-secondary dark:bg-muted";
}
