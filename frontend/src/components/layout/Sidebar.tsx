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
  Check,
  ChevronDown,
  Compass,
  ExternalLink,
  FlaskConical,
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
    hint: "Unified cockpit: 4-Gate Desk, signals, bottoms, sectors & risk",
  },
  {
    href: "/cview/",
    label: "Charts",
    icon: Activity,
    hint: "Original ChartDesk powered by live DhanHQ v2 data",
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
        href: "/recommendations?tab=sr",
        label: "S/R Buy Zones",
        icon: Target,
        hint: "2Y Support floors, turnaround & falling-knife checks",
        matchPrefixes: ["/support-resistance"],
      },
      {
        href: "/recommendations?tab=orderblocks",
        label: "Order Blocks",
        icon: Layers,
        hint: "Institutional OB & volume-at-price flow terminal",
        matchPrefixes: ["/orderblocks"],
      },
      {
        href: "/footprint",
        label: "Footprint",
        icon: Activity,
        hint: "Orderflow Bid×Ask clusters, Delta, POC & Time & Sales (openalgo-charts)",
        matchPrefixes: ["/futprint"],
      },
      {
        href: "/etfs",
        label: "ETFs & Indices",
        icon: Layers,
        hint: "Nifty 50, Nifty 100, Sector & Hedge ETFs, comparator & risk ladder",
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
        href: "/predictor?tab=ml_tech",
        label: "Technicals & Guard",
        icon: ShieldCheck,
        hint: "20+ indicators & 8-layer protection guard",
        matchPrefixes: ["/technicals"],
      },
      {
        href: "/sectors?tab=quant_lab",
        label: "Quant Lab",
        icon: Activity,
        hint: "Pairs, regime & custom quant strategies",
        matchPrefixes: ["/strategies"],
      },
      {
        href: "/quant-playbook",
        label: "Quant Playbook",
        icon: FlaskConical,
        hint: "14 hedge-fund strategies, NSE radar & tagged CNC signals",
      },
      {
        href: "/quant-desk",
        label: "Quant Desk 24/7",
        icon: ShieldCheck,
        hint: "7-Test Gate funnel, Look-Ahead Critic & morning memo",
      },
      {
        href: "/sectors?tab=watchlists",
        label: "CSV Lists",
        icon: List,
        hint: "Manage stock universes & uploaded CSV lists",
        matchPrefixes: ["/universes"],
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
  const baseHref = item.href.split("?")[0];
  const prefixes = [baseHref, ...(item.matchPrefixes || [])];
  return prefixes.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

function BrandMark({ onClick }: { onClick?: () => void }) {
  return (
    <Link
      href="/terminal"
      onClick={onClick}
      className="flex items-center gap-2 rounded-[6px] shrink-0 focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
    >
      <div className="flex h-[22px] w-[22px] items-center justify-center rounded-[5px] bg-primary" aria-hidden="true">
        <TrendingUp className="h-3.5 w-3.5 text-primary-foreground" />
      </div>
      <span className="font-bold text-[14px] tracking-[-0.01em] leading-none text-foreground">
        AquaPro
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
      <header className="fixed top-0 inset-x-0 z-50 h-[46px] bg-sidebar border-b border-border">
        <div className="h-full max-w-[1720px] mx-auto px-2.5 sm:px-3 flex items-center justify-between gap-2">
          {/* Left: Mobile Trigger, ChartDesk-style Brand & Segmented Topbar Menu */}
          <div className="flex items-center gap-1.5 min-w-0">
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
                <Menu className="h-4.5 w-4.5" aria-hidden="true" />
              </Button>
              <BrandMark />
            </div>

            <span className="hidden lg:block w-px h-5 bg-border mx-1.5 shrink-0" aria-hidden="true" />

            <nav
              aria-label="Primary navigation"
              className="hidden lg:flex items-center gap-0.5 min-w-0 shrink-0"
            >
              {PRIMARY_LINKS.map((item) => {
                const active = isNavActive(pathname, item);
                const ItemIcon = item.icon;
                const isCview = item.href === "/cview/";
                const cls = `inline-flex items-center gap-1.5 h-7 px-2.5 rounded-[6px] text-[12.5px] font-medium whitespace-nowrap transition-smooth ${
                  active
                    ? "bg-accent text-accent-foreground font-semibold"
                    : isCview
                      ? "text-accent-foreground hover:bg-secondary font-medium"
                      : "text-foreground/85 hover:text-foreground hover:bg-secondary"
                }`;
                if (isCview) {
                  return (
                    <a key={item.href} href={item.href} title={item.hint} className={cls}>
                      <span className="h-1.5 w-1.5 rounded-full bg-[var(--cd-up)] shrink-0" aria-hidden="true" />
                      {item.label}
                    </a>
                  );
                }
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    title={item.hint}
                    className={cls}
                  >
                    <ItemIcon
                      className={`h-3.5 w-3.5 shrink-0 ${active ? "text-accent-foreground" : "text-muted-foreground"}`}
                      aria-hidden="true"
                    />
                    {item.label}
                  </Link>
                );
              })}

              <span className="w-px h-5 bg-border mx-1.5 shrink-0" aria-hidden="true" />

              {/* ChartDesk-style Research Dropdown Menu */}
              <div ref={dropdownRef} className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={researchOpen}
                  onClick={() => setResearchOpen((v) => !v)}
                  className={`inline-flex items-center gap-1.5 h-7 px-2.5 rounded-[6px] text-[12.5px] font-medium whitespace-nowrap transition-smooth ${
                    activeResearchItem || researchOpen
                      ? "bg-accent text-accent-foreground font-semibold"
                      : "text-foreground/85 hover:text-foreground hover:bg-secondary"
                  }`}
                >
                  <Radar
                    className={`h-3.5 w-3.5 shrink-0 ${activeResearchItem || researchOpen ? "text-accent-foreground" : "text-muted-foreground"}`}
                    aria-hidden="true"
                  />
                  <span>{activeResearchItem ? activeResearchItem.label : "Research"}</span>
                  <ChevronDown
                    className={`h-3 w-3 opacity-75 transition-transform ${researchOpen ? "rotate-180" : ""}`}
                    aria-hidden="true"
                  />
                </button>

                {researchOpen && (
                  <div
                    role="menu"
                    className="absolute left-0 top-[calc(100%+6px)] z-50 w-[510px] rounded-[8px] border border-border bg-popover p-2 cd-shadow-1"
                  >
                    <div className="grid grid-cols-2 gap-2">
                      {RESEARCH_GROUPS.map((group) => (
                        <div key={group.title} className="space-y-0.5">
                          <p className="px-2.5 pt-1 pb-1 text-[10.5px] font-bold uppercase tracking-[0.06em] text-muted-foreground">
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
                                className={`flex items-start gap-2 rounded-[6px] px-2.5 py-1.5 transition-smooth ${
                                  active
                                    ? "bg-accent text-accent-foreground"
                                    : "hover:bg-secondary text-foreground"
                                }`}
                              >
                                <ItemIcon
                                  className={`h-3.5 w-3.5 mt-0.5 shrink-0 ${active ? "text-accent-foreground" : "text-muted-foreground"}`}
                                  aria-hidden="true"
                                />
                                <span className="min-w-0 flex-1">
                                  <span className="block text-[12.5px] font-medium leading-tight">
                                    {item.label}
                                  </span>
                                  <span className="block text-[11px] text-muted-foreground leading-snug mt-0.5">
                                    {item.hint}
                                  </span>
                                </span>
                                {active && (
                                  <Check className="h-3.5 w-3.5 mt-0.5 shrink-0 text-accent-foreground" aria-hidden="true" />
                                )}
                              </Link>
                            );
                          })}
                        </div>
                      ))}
                    </div>
                    <div className="mt-2 pt-2 border-t border-border flex items-center justify-between px-2 text-[11.5px]">
                      <a
                        href="/cview/"
                        className="inline-flex items-center gap-1.5 text-accent-foreground font-medium hover:underline"
                      >
                        <span className="h-1.5 w-1.5 rounded-full bg-[var(--cd-up)]" aria-hidden="true" />
                        Open Charts Live
                        <ExternalLink className="h-3 w-3" aria-hidden="true" />
                      </a>
                      <Link
                        href="/settings"
                        onClick={() => setResearchOpen(false)}
                        className="text-muted-foreground hover:text-foreground"
                      >
                        Settings &amp; Brokers
                      </Link>
                    </div>
                  </div>
                )}
              </div>
            </nav>
          </div>

          {/* Right: ChartDesk-style Utility Group */}
          <div className="flex items-center gap-1 shrink-0">
            <div className="hidden lg:flex items-center gap-1">
              <UniversePicker
                compact
                variant="select"
                value={universe}
                onChange={setUniverse}
                showUploadButton
              />
              <GlobalRefreshControl />
            </div>
            <div className="lg:hidden">
              <GlobalRefreshControl compact />
            </div>
            <span className="hidden xl:block w-px h-5 bg-border mx-1 shrink-0" aria-hidden="true" />
            <Link
              href="/settings#ai-ops"
              className="hidden xl:inline-flex items-center gap-1.5 rounded-full bg-secondary hover:bg-accent px-2.5 h-[22px] text-[11px] font-semibold whitespace-nowrap text-muted-foreground hover:text-foreground transition-smooth"
              title="View AI Ops per-call cost & $30 spending limit"
            >
              <span
                className={`h-[7px] w-[7px] rounded-full ${
                  aiBudget?.status === "exhausted"
                    ? "bg-[var(--cd-down)]"
                    : aiBudget?.status === "warning"
                      ? "bg-[var(--cd-warn)]"
                      : "bg-[var(--cd-up)]"
                }`}
                aria-hidden="true"
              />
              {aiBudget
                ? `AI $${aiBudget.remaining_usd.toFixed(2)}/$${aiBudget.limit_usd.toFixed(0)}`
                : "AI Budget"}
            </Link>
            <span className="hidden lg:block w-px h-5 bg-border mx-1 shrink-0" aria-hidden="true" />
            <Link
              href="/settings"
              aria-current={settingsActive ? "page" : undefined}
              title="Settings & broker setup"
              aria-label="Settings"
              className={`hidden lg:inline-flex items-center justify-center h-7 w-7 rounded-[6px] transition-smooth ${
                settingsActive
                  ? "bg-accent text-accent-foreground"
                  : "text-muted-foreground hover:text-foreground hover:bg-secondary"
              }`}
            >
              <Settings className="h-4 w-4" aria-hidden="true" />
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
                    const cls = `flex items-center gap-3 px-3 py-2 rounded-[6px] text-[13px] transition-smooth ${
                      active
                        ? "bg-accent text-accent-foreground font-semibold"
                        : "text-foreground/85 hover:text-foreground hover:bg-secondary"
                    }`;
                    if (item.href === "/cview/") {
                      return (
                        <a key={item.href} href={item.href} onClick={() => setMobileOpen(false)} className={cls}>
                          <item.icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                          <span>{item.label}</span>
                        </a>
                      );
                    }
                    return (
                      <Link
                        key={item.href}
                        href={item.href}
                        onClick={() => setMobileOpen(false)}
                        aria-current={active ? "page" : undefined}
                        className={cls}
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
