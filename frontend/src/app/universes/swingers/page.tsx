"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

export default function SwingersRedirectPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace("/universes");
  }, [router]);

  return (
    <div className="p-6 text-sm text-muted-foreground">
      Redirecting to Watchlists &amp; High-Swing Screener...
    </div>
  );
}
