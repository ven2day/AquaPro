"use client";

import { Suspense, useEffect } from "react";
import { useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import { cviewUrl } from "@/lib/cview";

function ChartsRedirectInner() {
  const params = useSearchParams();

  useEffect(() => {
    const sym = params.get("symbol") || params.get("ticker");
    const iv = params.get("interval");
    window.location.replace(cviewUrl(sym, iv));
  }, [params]);

  return (
    <div className="p-10 flex items-center justify-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="h-4 w-4 animate-spin text-primary" />
      Opening Charts…
    </div>
  );
}

export default function ChartsRedirect() {
  return (
    <Suspense
      fallback={
        <div className="p-10 flex items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin text-primary" /> Opening Charts…
        </div>
      }
    >
      <ChartsRedirectInner />
    </Suspense>
  );
}
