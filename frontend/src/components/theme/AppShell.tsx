"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Sidebar } from "@/components/layout/Sidebar";
import { MainContent } from "@/components/theme/MainContent";
import { Button } from "@/components/ui/button";
import { getAuthStatus, invalidateApiCache } from "@/lib/api";

/** Keep the authentication screen outside the authenticated application shell. */
export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [authReady, setAuthReady] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    const onAuthRequired = () => {
      setAuthReady(false);
      setAuthError(null);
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
    getAuthStatus({
      timeoutMs: 8_000,
      cacheTtlMs: retryCount > 0 ? 0 : undefined,
    })
      .then((result) => {
        if (!active) return;
        if (result.authenticated) {
          setAuthError(null);
          setAuthReady(true);
        } else {
          setAuthReady(false);
          setAuthError(null);
          router.replace(`/login?next=${encodeURIComponent(pathname || "/")}`);
        }
      })
      .catch((err: unknown) => {
        if (!active) return;
        setAuthReady(false);
        const message =
          err instanceof Error && err.message
            ? err.message
            : "Backend API did not respond in time.";
        setAuthError(message);
      });

    return () => {
      active = false;
    };
  }, [pathname, router, retryCount]);

  const handleRetry = useCallback(() => {
    invalidateApiCache("/api/auth/status");
    setAuthError(null);
    setRetryCount((n) => n + 1);
  }, []);

  if (pathname === "/login") {
    return (
      <main id="main-content" tabIndex={-1} className="flex-1 min-h-screen bg-background">
        {children}
      </main>
    );
  }
  if (!authReady && authError) {
    return (
      <main
        id="main-content"
        tabIndex={-1}
        className="flex-1 min-h-screen bg-background flex items-center justify-center p-6 font-mono"
        role="alert"
      >
        <div className="w-full max-w-md rounded-xl border border-border bg-card p-6 space-y-4">
          <div className="space-y-1">
            <p className="text-[11px] uppercase tracking-widest text-destructive font-semibold">
              Backend Connection Issue
            </p>
            <h1 className="text-base font-bold text-foreground">
              Unable to verify workspace session
            </h1>
            <p className="text-xs text-muted-foreground leading-relaxed">
              The AquaPro API server (<code className="text-foreground">/api/auth/status</code>)
              timed out or could not be reached. Verify that the backend service is running, then retry.
            </p>
          </div>
          <p className="rounded-md bg-muted/60 px-3 py-2 text-[11px] text-muted-foreground break-words">
            {authError}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" size="sm" onClick={handleRetry} className="font-mono text-xs">
              Retry Connection
            </Button>
            <Link
              href={`/login?next=${encodeURIComponent(pathname || "/")}`}
              className="inline-flex h-8 items-center justify-center rounded-md border border-border px-3 text-xs font-mono text-muted-foreground hover:text-foreground hover:bg-muted/50"
            >
              Go to Sign In
            </Link>
          </div>
        </div>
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
