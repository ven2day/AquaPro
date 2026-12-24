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
  Briefcase,
  Compass,
  FlaskConical,
  Home,
  LogOut,
  Menu,
  Newspaper,
  Radar,
  Radio,
  Settings,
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

const NAV_LINKS: NavItem[] = [
  { href: "/", label: "Today", icon: Home, hint: "Daily verdict, top picks & next-day queue" },
  {
    href: "/recommendations",
    label: "Signals",
    icon: Radio,
    hint: "Signals, Support & Resistance, Order Blocks, Movers & CAS",
    matchPrefixes: ["/orderblocks", "/support-resistance", "/scanner"],
  },
  {
    href: "/predictor",
    label: "Predict",
    icon: Radar,
    hint: "All 6 models, 1Y–5Y accuracy proof, Technicals & AI Brain",
    matchPrefixes: ["/technicals", "/analysis"],
  },
  {
    href: "/sectors",
    label: "Sectors",
    icon: Compass,
    hint: "RRG sector radar, cyclical seasonality, quant pairs & CSV lists",
    matchPrefixes: ["/universes", "/strategies"],
  },
  {
    href: "/simulation",
    label: "Lab",
    icon: FlaskConical,
    hint: "Paper trades, 18-strategy auto-paper, backtests & calibration",
  },
  {
    href: "/equity-portfolio-analysis",
    label: "Brokers",
    icon: Briefcase,
    hint: "Portfolio holdings, live P&L, Auto-Sell (Dhan & Kite) & broker sync",
    matchPrefixes: ["/dhan"],
  },
  { href: "/news", label: "News", icon: Newspaper, hint: "Market news feeds & Dhan sentiment" },
];

const MOBILE_GROUPS: { title: string; items: NavItem[] }[] = [
  { title: "WORKSPACES", items: NAV_LINKS },
  {
    title: "SYSTEM",
    items: [{ href: "/settings", label: "Settings", icon: Settings, hint: "API keys, AI Ops & broker setup" }],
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
  const [aiBudget, setAiBudget] = useState<BudgetPill | null>(cachedAiBudget);

  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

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
    try {
      await logout();
      router.replace("/login");
      router.refresh();
    } catch {
      toast.error("Unable to sign out. Please try again.");
    }
  };

  const settingsActive = pathname === "/settings" || pathname.startsWith("/settings/");

  return (
    <>
      <header className="fixed top-0 inset-x-0 z-50 h-12 bg-sidebar/95 backdrop-blur-md border-b border-sidebar-border">
        <div className="h-full max-w-[1720px] mx-auto px-2.5 sm:px-3.5 flex items-center justify-between gap-2 xl:gap-3">
          {/* Left: Mobile Drawer Trigger, Brand & Flat Primary Navigation */}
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
              className="hidden lg:flex items-center gap-0.5 xl:gap-1 min-w-0 shrink-0"
            >
              {NAV_LINKS.map((item) => {
                const active = isNavActive(pathname, item);
                const ItemIcon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    title={item.hint}
                    className={`inline-flex items-center gap-1.5 px-2 py-1 rounded text-[11px] font-mono uppercase tracking-wide whitespace-nowrap transition-smooth ${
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
