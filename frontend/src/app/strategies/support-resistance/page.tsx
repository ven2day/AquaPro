"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

export default function SupportResistanceRedirectPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace("/technicals");
  }, [router]);

  return (
    <div className="p-6 text-sm text-muted-foreground">
      Redirecting to Technicals &amp; Support/Resistance...
    </div>
  );
}
