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
  Home,
  Radio,
  Radar,
  History,
  Target,
  Search,
  CandlestickChart,
  FlaskConical,
  Settings,
  TrendingUp,
  Newspaper,
  Brain,
  PieChart,
  LogOut,
  ShieldCheck,
  Zap,
  Menu,
  ChevronDown,
  Compass,
  Layers,
  Flame,
  type LucideIcon,
} from "lucide-react";

type NavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  hint?: string;
};

type NavSection = {
  heading?: string;
  items: NavItem[];
};

type NavMenuGroup = {
  id: string;
  label: string;
  icon: LucideIcon;
  sections: NavSection[];
};

const PRIMARY_NAV_LINKS: NavItem[] = [
  { href: "/", label: "Today", icon: Home, hint: "Daily verdict, top picks & next-day queue" },
  { href: "/recommendations", label: "Signals", icon: Radio, hint: "Signals, S/R buy zones, Order Blocks, Thresholds & CAS" },
  { href: "/predictor", label: "Predict & AI", icon: Radar, hint: "All 6 models, Actual vs Predicted chart, 1Y-5Y accuracy, Technicals & AI" },
];

const RESEARCH_SECTION: NavSection[] = [
  {
    heading: "Predict, Accuracy & AI",
    items: [
      { href: "/predictor", label: "All Models & Actual vs Pred", icon: Radar, hint: "6-model consensus, ZigZag swings & 1-click AI verdict" },
      { href: "/predictor?tab=accuracy_scan", label: "Universe Accuracy Scanner", icon: History, hint: "Stocks ranked by 1Y/2Y/3Y/5Y win rates" },
      { href: "/predictor?tab=ml_tech", label: "ML, 20+ Technicals & S/R", icon: ShieldCheck, hint: "LightGBM 5-20D, 8-layer Guard & S/R pivots" },
      { href: "/predictor?tab=debate", label: "Deep AI Debate & Journal", icon: Brain, hint: "Multi-agent bull/bear debate & trade journal" },
    ],
  },
  {
    heading: "Signals, Sectors & Lab",
    items: [
      { href: "/recommendations?tab=sr", label: "Support & Resistance", icon: Target, hint: "Buy-only S/R universe screener" },
      { href: "/recommendations?tab=orderblocks", label: "Order Blocks & Flow", icon: Layers, hint: "OB zones, volume profile & flow confluence" },
      { href: "/sectors", label: "Sectors, Seasonality & Pairs", icon: Compass, hint: "RRG sector radar, cyclical seasonality, quant pairs & CSV lists" },
      { href: "/news", label: "Market News & Sentiment", icon: Newspaper, hint: "RSS feeds & Dhan sentiment news" },
    ],
  },
];

const TOOLS_LAB_SECTION: NavSection[] = [
  {
    heading: "Portfolio & Execution",
    items: [
      { href: "/equity-portfolio-analysis", label: "Portfolio", icon: PieChart, hint: "Holdings, live P&L, 8-layer guard & risk" },
      { href: "/equity-portfolio-analysis?tab=autosell", label: "Auto-Sell (Dhan & Kite)", icon: Target, hint: "Automated daily sell & Kite 365d GTT rules" },
      { href: "/equity-portfolio-analysis?tab=brokers", label: "Dhan & Kite Sync", icon: Zap, hint: "Broker credentials, TOTP & 1-click Kite OAuth" },
    ],
  },
  {
    heading: "Simulation & Calibration",
    items: [
      { href: "/simulation", label: "Paper & Backtest Lab", icon: FlaskConical, hint: "Paper trades, auto-paper & 1Y backtests" },
      { href: "/simulation?tab=calibration", label: "Weights & Calibration", icon: Brain, hint: "Signal weights, shadow trades & verdict checks" },
      { href: "/recommendations?tab=movers", label: "Movers & CAS Auction", icon: TrendingUp, hint: "NSE movers & Closing Auction session" },
    ],
  },
];

const TOP_GROUPS: NavMenuGroup[] = [
  {
    id: "research",
    label: "Research",
    icon: CandlestickChart,
    sections: RESEARCH_SECTION,
  },
  {
    id: "brokers",
    label: "Brokers",
    icon: Compass,
    sections: TOOLS_LAB_SECTION,
  },
];

const ALL_MOBILE_GROUPS: { title?: string; items: NavItem[] }[] = [
  { title: "CORE WORKFLOW", items: PRIMARY_NAV_LINKS },
  { title: "RESEARCH", items: [...RESEARCH_SECTION[0].items, ...RESEARCH_SECTION[1].items] },
  { title: "BROKERS", items: [...TOOLS_LAB_SECTION[0].items, ...TOOLS_LAB_SECTION[1].items] },
  { items: [{ href: "/settings", label: "Settings", icon: Settings }] },
];

function isPathActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

function BrandMark({ onClick }: { onClick?: () => void }) {
  return (
    <Link
      href="/"
      onClick={onClick}
      className="flex items-center gap-2 rounded-lg shrink-0 focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
    >
      <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary shadow-xs" aria-hidden="true">
        <TrendingUp className="h-4 w-4 text-primary-foreground" />
      </div>
      <span className="font-semibold text-base tracking-tight leading-none">
        Aqua<span className="text-primary">Pro</span>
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
  const [openMenu, setOpenMenu] = useState<string | null>(null);
  const [aiBudget, setAiBudget] = useState<BudgetPill | null>(cachedAiBudget);
  const navRef = useRef<HTMLDivElement>(null);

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

  useEffect(() => {
    const onMouseDown = (e: MouseEvent) => {
      if (navRef.current && !navRef.current.contains(e.target as Node)) {
        setOpenMenu(null);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpenMenu(null);
    };
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, []);

  const signOut = async () => {
    setMobileOpen(false);
    setOpenMenu(null);
    try {
      await logout();
      router.replace("/login");
      router.refresh();
    } catch {
      toast.error("Unable to sign out. Please try again.");
    }
  };

  return (
    <>
      <header className="fixed top-0 inset-x-0 z-50 h-14 bg-sidebar/95 backdrop-blur-md border-b border-sidebar-border">
        <div
          ref={navRef}
          className="h-full max-w-[1440px] mx-auto px-3 sm:px-5 flex items-center justify-between gap-2 xl:gap-4"
        >
          {/* Left: Mobile Drawer Trigger, Brand & Primary Navigation (Desktop >= lg) */}
          <div className="flex items-center gap-2 xl:gap-4 min-w-0">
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
              <BrandMark onClick={() => setOpenMenu(null)} />
            </div>

            <nav
              aria-label="Primary navigation"
              className="hidden lg:flex items-center gap-0.5 xl:gap-1 min-w-0 shrink-0"
            >
              {PRIMARY_NAV_LINKS.map((item) => {
                const active = isPathActive(pathname, item.href);
                const ItemIcon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={() => setOpenMenu(null)}
                    aria-current={active ? "page" : undefined}
                    title={item.hint}
                    className={`inline-flex items-center gap-1.5 px-2 xl:px-2.5 py-1.5 rounded-lg text-[13px] xl:text-sm font-medium whitespace-nowrap transition-smooth ${
                      active
                        ? "bg-accent text-accent-foreground border border-primary/25 shadow-xs"
                        : "text-muted-foreground hover:text-foreground hover:bg-secondary/70"
                    }`}
                  >
                    <ItemIcon className={`h-3.5 w-3.5 shrink-0 ${active ? "text-primary" : ""}`} aria-hidden="true" />
                    {item.label}
                  </Link>
                );
              })}

              {TOP_GROUPS.map((group) => {
                const allGroupItems = group.sections.flatMap((s) => s.items);
                const groupActive = allGroupItems.some((item) => isPathActive(pathname, item.href));
                const isOpen = openMenu === group.id;
                const isWide = group.sections.length > 1;
                const GroupIcon = group.icon;

                return (
                  <div key={group.id} className="relative shrink-0">
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      aria-haspopup="true"
                      onClick={() => setOpenMenu((cur) => (cur === group.id ? null : group.id))}
                      className={`inline-flex items-center gap-1.5 px-2 xl:px-2.5 py-1.5 rounded-lg text-[13px] xl:text-sm font-medium whitespace-nowrap transition-smooth ${
                        groupActive || isOpen
                          ? "bg-accent text-accent-foreground border border-primary/25 shadow-xs"
                          : "text-muted-foreground hover:text-foreground hover:bg-secondary/70"
                      }`}
                    >
                      <GroupIcon className={`h-3.5 w-3.5 shrink-0 ${groupActive ? "text-primary" : ""}`} aria-hidden="true" />
                      {group.id === "portfolio-lab" ? (
                        <>
                          <span className="2xl:hidden">Portfolio</span>
                          <span className="hidden 2xl:inline">{group.label}</span>
                        </>
                      ) : (
                        group.label
                      )}
                      <ChevronDown
                        className={`h-3.5 w-3.5 opacity-70 transition-transform duration-150 ${isOpen ? "rotate-180" : ""}`}
                        aria-hidden="true"
                      />
                    </button>

                    {isOpen && (
                      <div
                        className={`absolute left-0 xl:left-1/2 xl:-translate-x-1/2 top-full mt-2 rounded-xl border border-border bg-popover p-3 shadow-xl z-50 ${
                          isWide ? "w-[540px] grid grid-cols-2 gap-3" : "w-[290px]"
                        }`}
                      >
                        {group.sections.map((section, si) => (
                          <div key={si} className="space-y-1">
                            {section.heading && (
                              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground/80 px-2.5 pb-1">
                                {section.heading}
                              </p>
                            )}
                            {section.items.map((item) => {
                              const active = isPathActive(pathname, item.href);
                              return (
                                <Link
                                  key={item.href}
                                  href={item.href}
                                  onClick={() => setOpenMenu(null)}
                                  aria-current={active ? "page" : undefined}
                                  className={`flex items-start gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-smooth ${
                                    active
                                      ? "bg-accent text-accent-foreground font-medium border border-primary/25"
                                      : "text-foreground/90 hover:bg-secondary/70"
                                  }`}
                                >
                                  <item.icon
                                    className={`h-4 w-4 mt-0.5 shrink-0 ${active ? "text-primary" : "text-muted-foreground"}`}
                                    aria-hidden="true"
                                  />
                                  <div className="min-w-0">
                                    <div className="leading-snug">{item.label}</div>
                                    {item.hint && (
                                      <div className="text-[11px] text-muted-foreground truncate">
                                        {item.hint}
                                      </div>
                                    )}
                                  </div>
                                </Link>
                              );
                            })}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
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
                onClick={() => setOpenMenu(null)}
                aria-current={isPathActive(pathname, "/settings") ? "page" : undefined}
                title="Settings & broker setup"
                aria-label="Settings"
                className={`inline-flex items-center gap-1.5 h-7 px-2 rounded-md text-xs font-medium whitespace-nowrap transition-smooth ${
                  isPathActive(pathname, "/settings")
                    ? "bg-accent text-accent-foreground border border-primary/25 shadow-xs"
                    : "text-muted-foreground hover:text-foreground hover:bg-secondary/70"
                }`}
              >
                <Settings
                  className={`h-3.5 w-3.5 shrink-0 ${isPathActive(pathname, "/settings") ? "text-primary" : ""}`}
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
            {ALL_MOBILE_GROUPS.map((group, gi) => (
              <div key={gi}>
                {group.title && (
                  <p className="text-[10px] font-semibold text-muted-foreground/80 uppercase tracking-wider px-3 mb-1.5">
                    {group.title}
                  </p>
                )}
                <div className="space-y-0.5">
                  {group.items.map((item) => {
                    const active = isPathActive(pathname, item.href);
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
