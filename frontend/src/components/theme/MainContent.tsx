"use client";

import { memo } from "react";

/** Memoized shell so theme toggles don't re-render the full page tree. */
export const MainContent = memo(function MainContent({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <main
      id="main-content"
      tabIndex={-1}
      className="flex-1 w-full min-w-0 pt-[46px] min-h-screen bg-background focus:outline-none"
    >
      <div className="max-w-[1720px] mx-auto w-full">{children}</div>
    </main>
  );
});
