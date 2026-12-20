"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";

function RedirectInner({
  targetPath,
  defaultTab,
  forwardSymbol = false,
  tabMap,
}: {
  targetPath: string;
  defaultTab?: string;
  forwardSymbol?: boolean;
  tabMap?: Record<string, string>;
}) {
  const router = useRouter();
  const params = useSearchParams();

  useEffect(() => {
    const rawTab = params.get("tab");
    const resolvedTab = (rawTab && tabMap?.[rawTab]) || defaultTab;
    const sym = (params.get("symbol") || params.get("ticker") || "").trim().toUpperCase();

    // Special tab-based route override (e.g. /dhan?tab=news -> /news?tab=sentiment)
    if (resolvedTab && resolvedTab.startsWith("/")) {
      router.replace(resolvedTab);
      return;
    }

    const qs = new URLSearchParams();
    if (resolvedTab) qs.set("tab", resolvedTab);
    if (forwardSymbol && sym) qs.set("symbol", sym);
    const suffix = qs.toString();
    router.replace(`${targetPath}${suffix ? `?${suffix}` : ""}`);
  }, [router, params, targetPath, defaultTab, forwardSymbol, tabMap]);

  return (
    <div className="p-10 flex items-center justify-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="h-4 w-4 animate-spin text-primary" />
      Redirecting to unified hub...
    </div>
  );
}

export function HubRedirect(props: {
  targetPath: string;
  defaultTab?: string;
  forwardSymbol?: boolean;
  tabMap?: Record<string, string>;
}) {
  return (
    <Suspense
      fallback={
        <div className="p-10 flex items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin text-primary" /> Redirecting...
        </div>
      }
    >
      <RedirectInner {...props} />
    </Suspense>
  );
}
