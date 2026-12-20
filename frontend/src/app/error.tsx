"use client";

import { useEffect } from "react";
import Link from "next/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { AlertTriangle, Home, RefreshCw } from "lucide-react";

export default function AppErrorBoundary({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error("[AquaPro UI Error]", error);
  }, [error]);

  return (
    <div className="p-6 max-w-2xl mx-auto mt-10">
      <Card className="border-destructive/40">
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 text-lg text-destructive">
            <AlertTriangle className="h-5 w-5" />
            Something went wrong on this page
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          <p className="text-muted-foreground">
            {error?.message || "An unexpected client rendering error occurred."}
          </p>
          {error?.digest && (
            <p className="text-xs font-mono text-muted-foreground">
              Ref: {error.digest}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={reset} className="gap-1.5">
              <RefreshCw className="h-4 w-4" />
              Try again
            </Button>
            <Link href="/">
              <Button type="button" variant="outline" className="gap-1.5">
                <Home className="h-4 w-4" />
                Back to Today&apos;s Desk
              </Button>
            </Link>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
