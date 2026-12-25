"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ThemeToggle } from "@/components/theme/ThemeToggle";
import { GlobalRefreshControl } from "@/components/layout/GlobalRefreshControl";
import { UniversePicker } from "@/components/UniversePicker";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { logout, getAIOpsSummary } from "@/lib/api";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { toast } from "sonner";
import {
  Activity,
  Briefcase,
  ChevronDown,
  Compass,
  FlaskConical,
  Home,
  Layers,
  List,
  LogOut,
  Menu,
  Newspaper,
  Radar,
  Radio,
  Settings,
  ShieldCheck,
  Target,
  TrendingUp,
  type LucideIcon,
} from "lucide-react";

type NavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  hint: string;
  matchPrefixes?: string[];
};

const PRIMARY_LINKS: NavItem[] = [
  {
    href: "/terminal",
    label: "Market",
    icon: TrendingUp,
    hint: "Full multi-panel cockpit: chart, blotter, sectors & risk",
  },
  {
    href: "/",
    label: "Desk",
    icon: Home,
    hint: "Single 4-gate Decision Desk: Buy Now, Holdings Action, Conflicts & Avoid",
  },
  {
    href: "/equity-portfolio-analysis",
    label: "Holdings",
    icon: Briefcase,
    hint: "Live Dhan & Kite portfolio, P&L & Auto-Sell rules",
    matchPrefixes: ["/dhan"],
  },
  {
    href: "/simulation",
    label: "Lab",
    icon: FlaskConical,
    hint: "Paper trades, ML auto-paper, backtests & calibration",
  },
];

const RESEARCH_GROUPS: { title: string; items: NavItem[] }[] = [
  {
    title: "SETUPS & PROOF",
    items: [
      {
        href: "/recommendations",
        label: "Signals",
        icon: Radio,
        hint: "Composite screener & intraday/swing signals",
        matchPrefixes: ["/scanner"],
      },
      {
        href: "/support-resistance",
        label: "S/R Buy Zones",
        icon: Target,
        hint: "2Y Support floors, turnaround & falling-knife checks",
      },
      {
        href: "/orderblocks",
        label: "Order Blocks",
        icon: Layers,
        hint: "Institutional OB & volume-at-price flow terminal",
      },
      {
        href: "/predictor",
        label: "6-Model Predictor",
        icon: Radar,
        hint: "Actual vs predicted ZigZag, 1Y–5Y proof & AI debate",
        matchPrefixes: ["/analysis"],
      },
    ],
  },
  {
    title: "CONTEXT & TOOLS",
    items: [
      {
        href: "/sectors",
        label: "Sector Radar",
        icon: Compass,
        hint: "RRG rotation & cyclical seasonality",
      },
      {
        href: "/news",
        label: "News Wire",
        icon: Newspaper,
        hint: "Market news feeds & Dhan sentiment",
      },
      {
        href: "/technicals",
        label: "Technicals & Guard",
        icon: ShieldCheck,
        hint: "20+ indicators & 8-layer protection guard",
      },
      {
        href: "/strategies/quant-lab",
        label: "Quant Lab",
        icon: Activity,
        hint: "Pairs, regime & custom quant strategies",
        matchPrefixes: ["/strategies"],
      },
      {
        href: "/universes",
        label: "CSV Lists",
        icon: List,
        hint: "Manage stock universes & uploaded CSV lists",
      },
    ],
  },
];

const ALL_RESEARCH_ITEMS: NavItem[] = RESEARCH_GROUPS.flatMap((g) => g.items);

const MOBILE_GROUPS: { title: string; items: NavItem[] }[] = [
  { title: "PRIMARY", items: PRIMARY_LINKS },
  ...RESEARCH_GROUPS,
  {
    title: "SYSTEM",
    items: [
      { href: "/settings", label: "Settings", icon: Settings, hint: "API keys, AI Ops & broker setup" },
    ],
  },
];

function isNavActive(pathname: string, item: NavItem) {
  if (item.href === "/") return pathname === "/";
  const prefixes = [item.href, ...(item.matchPrefixes || [])];
  return prefixes.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

function BrandMark({ onClick }: { onClick?: () => void }) {
  return (
    <Link
      href="/"
      onClick={onClick}
      className="flex items-center gap-2 rounded-lg shrink-0 focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
    >
      <div className="flex h-6 w-6 items-center justify-center rounded bg-primary shadow-xs" aria-hidden="true">
        <TrendingUp className="h-3.5 w-3.5 text-primary-foreground" />
      </div>
      <span className="font-bold text-sm tracking-tight leading-none font-mono">
        AQUA<span className="text-primary">PRO</span>
      </span>
    </Link>
  );
}

type BudgetPill = { remaining_usd: number; limit_usd: number; status: string };
let cachedAiBudget: BudgetPill | null = null;

export function Sidebar() {
  const pathname = usePathname();
  const router = useRouter();
  const universe = useRecommendationWorkflowStore((s) => s.universe) || "nifty100_plus_csv";
  const setUniverse = useRecommendationWorkflowStore((s) => s.setUniverse);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [researchOpen, setResearchOpen] = useState(false);
  const [aiBudget, setAiBudget] = useState<BudgetPill | null>(cachedAiBudget);

  const dropdownRef = useRef<HTMLDivElement | null>(null);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!researchOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setResearchOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setResearchOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [researchOpen]);

  const loadBudget = useCallback(() => {
    getAIOpsSummary(5)
      .then((res) => {
        if (!mountedRef.current) return;
        const b = (res as { budget?: BudgetPill })?.budget;
        if (b) {
          cachedAiBudget = b;
          setAiBudget(b);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    loadBudget();
  }, [loadBudget]);

  useVisibleInterval(loadBudget, 60_000);

  const signOut = async () => {
    setMobileOpen(false);
    setResearchOpen(false);
    try {
      await logout();
      router.replace("/login");
      router.refresh();
    } catch {
      toast.error("Unable to sign out. Please try again.");
    }
  };

  const settingsActive = pathname === "/settings" || pathname.startsWith("/settings/");
  const activeResearchItem = ALL_RESEARCH_ITEMS.find((it) => isNavActive(pathname, it));

  return (
    <>
      <header className="fixed top-0 inset-x-0 z-50 h-12 bg-sidebar/95 backdrop-blur-md border-b border-sidebar-border">
        <div className="h-full max-w-[1720px] mx-auto px-2.5 sm:px-3.5 flex items-center justify-between gap-2 xl:gap-3">
          {/* Left: Mobile Drawer Trigger, Brand & 4-Destination Clean Navigation */}
          <div className="flex items-center gap-2 xl:gap-3 min-w-0">
            <div className="flex items-center gap-2 shrink-0">
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                className="lg:hidden"
                onClick={() => setMobileOpen(true)}
                aria-label="Open navigation menu"
                aria-expanded={mobileOpen}
              >
                <Menu className="h-5 w-5" aria-hidden="true" />
              </Button>
              <BrandMark />
            </div>

            <nav
              aria-label="Primary navigation"
              className="hidden lg:flex items-center gap-1 min-w-0 shrink-0"
            >
              {PRIMARY_LINKS.map((item) => {
                const active = isNavActive(pathname, item);
                const ItemIcon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    title={item.hint}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-[11px] font-mono uppercase tracking-wide whitespace-nowrap transition-smooth ${
                      active
                        ? "bg-accent text-accent-foreground border border-primary/40 font-semibold"
                        : "text-muted-foreground hover:text-foreground hover:bg-secondary/70 border border-transparent"
                    }`}
                  >
                    <ItemIcon className={`h-3.5 w-3.5 shrink-0 ${active ? "text-primary" : ""}`} aria-hidden="true" />
                    {item.label}
                  </Link>
                );
              })}

              {/* Consolidated Research Dropdown */}
              <div ref={dropdownRef} className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={researchOpen}
                  onClick={() => setResearchOpen((v) => !v)}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-[11px] font-mono uppercase tracking-wide whitespace-nowrap transition-smooth ${
                    activeResearchItem || researchOpen
                      ? "bg-accent text-accent-foreground border border-primary/40 font-semibold"
                      : "text-muted-foreground hover:text-foreground hover:bg-secondary/70 border border-transparent"
                  }`}
                >
                  <Radar className={`h-3.5 w-3.5 shrink-0 ${activeResearchItem ? "text-primary" : ""}`} aria-hidden="true" />
                  <span>{activeResearchItem ? `Research · ${activeResearchItem.label}` : "Research"}</span>
                  <ChevronDown
                    className={`h-3 w-3 transition-transform ${researchOpen ? "rotate-180" : ""}`}
                    aria-hidden="true"
                  />
                </button>

                {researchOpen && (
                  <div
                    role="menu"
                    className="absolute left-0 top-[calc(100%+6px)] z-50 w-[520px] rounded-lg border border-border bg-popover p-2.5 shadow-xl grid grid-cols-2 gap-3"
                  >
                    {RESEARCH_GROUPS.map((group) => (
                      <div key={group.title} className="space-y-1">
                        <p className="px-2 pt-0.5 pb-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                          {group.title}
                        </p>
                        {group.items.map((item) => {
                          const active = isNavActive(pathname, item);
                          const ItemIcon = item.icon;
                          return (
                            <Link
                              key={item.href}
                              href={item.href}
                              role="menuitem"
                              onClick={() => setResearchOpen(false)}
                              className={`flex items-start gap-2 rounded-md px-2 py-1.5 transition-smooth ${
                                active
                                  ? "bg-accent text-accent-foreground border border-primary/30"
                                  : "hover:bg-secondary/70 border border-transparent"
                              }`}
                            >
                              <ItemIcon
                                className={`h-3.5 w-3.5 mt-0.5 shrink-0 ${active ? "text-primary" : "text-muted-foreground"}`}
                                aria-hidden="true"
                              />
                              <span className="min-w-0">
                                <span className="block text-xs font-medium leading-tight text-foreground">
                                  {item.label}
                                </span>
                                <span className="block text-[10px] text-muted-foreground leading-snug mt-0.5">
                                  {item.hint}
                                </span>
                              </span>
                            </Link>
                          );
                        })}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </nav>
          </div>

          {/* Right: Global Universe & Refresh + Settings + AI Budget + Theme + Sign Out */}
          <div className="flex items-center gap-1.5 shrink-0">
            <div className="hidden lg:flex items-center gap-1.5 pr-1.5 border-r border-border/60">
              <UniversePicker
                compact
                variant="select"
                value={universe}
                onChange={setUniverse}
                showUploadButton
              />
              <GlobalRefreshControl />
              <Link
                href="/settings"
                aria-current={settingsActive ? "page" : undefined}
                title="Settings & broker setup"
                aria-label="Settings"
                className={`inline-flex items-center gap-1.5 h-7 px-2 rounded-md text-xs font-medium whitespace-nowrap transition-smooth ${
                  settingsActive
                    ? "bg-accent text-accent-foreground border border-primary/25 shadow-xs"
                    : "text-muted-foreground hover:text-foreground hover:bg-secondary/70"
                }`}
              >
                <Settings
                  className={`h-3.5 w-3.5 shrink-0 ${settingsActive ? "text-primary" : ""}`}
                  aria-hidden="true"
                />
                <span className="hidden 2xl:inline">Settings</span>
              </Link>
            </div>
            <div className="lg:hidden">
              <GlobalRefreshControl compact />
            </div>
            <Link
              href="/settings#ai-ops"
              className="hidden xl:inline-flex items-center gap-1.5 rounded-full bg-secondary hover:bg-secondary/80 px-2.5 py-1 text-[10px] font-medium whitespace-nowrap text-secondary-foreground transition-smooth"
              title="View AI Ops per-call cost & $30 spending limit"
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  aiBudget?.status === "exhausted"
                    ? "bg-red-500"
                    : aiBudget?.status === "warning"
                      ? "bg-amber-500"
                      : "bg-emerald-500"
                }`}
                aria-hidden="true"
              />
              {aiBudget
                ? `AI: $${aiBudget.remaining_usd.toFixed(2)}/$${aiBudget.limit_usd.toFixed(0)}`
                : "AI Budget"}
            </Link>
            <ThemeToggle compact />
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={signOut}
              title="Sign out"
              aria-label="Sign out"
              className="hidden sm:inline-flex h-7 w-7 text-muted-foreground hover:text-foreground"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
        </div>
      </header>

      {/* Mobile Navigation Drawer (< lg) */}
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent side="left" className="w-72 p-0 bg-sidebar text-sidebar-foreground flex flex-col">
          <SheetHeader className="px-5 py-4 border-b border-sidebar-border text-left">
            <SheetTitle className="sr-only">AquaPro Navigation</SheetTitle>
            <BrandMark onClick={() => setMobileOpen(false)} />
          </SheetHeader>
          <nav aria-label="Mobile navigation" className="flex-1 p-3 space-y-4 overflow-y-auto custom-scrollbar">
            {MOBILE_GROUPS.map((group) => (
              <div key={group.title}>
                <p className="text-[10px] font-semibold text-muted-foreground/80 uppercase tracking-wider px-3 mb-1.5">
                  {group.title}
                </p>
                <div className="space-y-0.5">
                  {group.items.map((item) => {
                    const active = isNavActive(pathname, item);
                    return (
                      <Link
                        key={item.href}
                        href={item.href}
                        onClick={() => setMobileOpen(false)}
                        aria-current={active ? "page" : undefined}
                        className={`flex items-center gap-3 px-3 py-2 rounded-lg text-sm transition-smooth ${
                          active
                            ? "bg-accent text-accent-foreground font-medium border border-primary/25 shadow-xs"
                            : "text-muted-foreground hover:text-foreground hover:bg-secondary/70"
                        }`}
                      >
                        <item.icon className={`h-4 w-4 shrink-0 ${active ? "text-primary" : ""}`} aria-hidden="true" />
                        <span>{item.label}</span>
                      </Link>
                    );
                  })}
                </div>
              </div>
            ))}
          </nav>
          <div className="p-4 border-t border-sidebar-border space-y-3">
            <div className="space-y-1">
              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">Active Universe</p>
              <UniversePicker
                variant="select"
                value={universe}
                onChange={setUniverse}
                showUploadButton
                className="w-full"
              />
            </div>
            <Link
              href="/settings#ai-ops"
              onClick={() => setMobileOpen(false)}
              className="inline-flex w-full items-center justify-between gap-2 rounded-lg bg-secondary hover:bg-secondary/80 px-3 py-2 text-xs font-medium text-secondary-foreground transition-smooth"
            >
              <span className="inline-flex items-center gap-2">
                <span
                  className={`h-2 w-2 rounded-full ${
                    aiBudget?.status === "exhausted"
                      ? "bg-red-500"
                      : aiBudget?.status === "warning"
                        ? "bg-amber-500"
                        : "bg-emerald-500"
                  }`}
                  aria-hidden="true"
                />
                {aiBudget
                  ? `AI: $${aiBudget.remaining_usd.toFixed(2)}/$${aiBudget.limit_usd.toFixed(0)}`
                  : "AI Budget"}
              </span>
            </Link>
            <button
              type="button"
              onClick={signOut}
              className="flex items-center gap-2 text-xs text-muted-foreground hover:text-foreground transition-colors"
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" /> Sign out
            </button>
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
