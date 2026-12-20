"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Sidebar } from "@/components/layout/Sidebar";
import { MainContent } from "@/components/theme/MainContent";
import { getAuthStatus } from "@/lib/api";

/** Keep the authentication screen outside the authenticated application shell. */
export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [authReady, setAuthReady] = useState(false);

  useEffect(() => {
    const onAuthRequired = () => {
      setAuthReady(false);
      if (pathname !== "/login") {
        router.replace(`/login?next=${encodeURIComponent(pathname || "/")}`);
      }
    };
    window.addEventListener("trading-agent:auth-required", onAuthRequired);
    return () => window.removeEventListener("trading-agent:auth-required", onAuthRequired);
  }, [pathname, router]);

  useEffect(() => {
    if (pathname === "/login") return;

    let active = true;
    getAuthStatus()
      .then((result) => {
        if (!active) return;
        if (result.authenticated) {
          setAuthReady(true);
        } else {
          setAuthReady(false);
          router.replace(`/login?next=${encodeURIComponent(pathname || "/")}`);
        }
      })
      .catch(() => {
        if (active) {
          setAuthReady(false);
          router.replace(`/login?next=${encodeURIComponent(pathname || "/")}`);
        }
      });

    return () => {
      active = false;
    };
  }, [pathname, router]);

  if (pathname === "/login") {
    return (
      <main id="main-content" tabIndex={-1} className="flex-1 min-h-screen bg-background">
        {children}
      </main>
    );
  }
  if (!authReady) {
    return (
      <main
        id="main-content"
        className="flex-1 min-h-screen bg-background p-6 max-w-7xl mx-auto space-y-4"
        role="status"
        aria-busy="true"
        aria-label="Loading workspace"
      >
        <div className="h-8 w-56 rounded-lg bg-muted animate-pulse" />
        <div className="h-20 rounded-xl bg-muted/70 animate-pulse" />
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="h-44 rounded-xl bg-muted/60 animate-pulse" />
          <div className="h-44 rounded-xl bg-muted/60 animate-pulse" />
        </div>
        <span className="sr-only">Verifying session and loading AquaPro workspace…</span>
      </main>
    );
  }
  return (
    <>
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-[100] focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-sm focus:font-medium focus:text-primary-foreground focus:shadow-lg"
      >
        Skip to main content
      </a>
      <Sidebar />
      <MainContent>{children}</MainContent>
    </>
  );
}
