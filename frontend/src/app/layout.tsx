import type { Metadata, Viewport } from "next";
import "./globals.css";
import { ThemeProvider } from "@/components/theme/ThemeProvider";
import { ThemedToaster } from "@/components/theme/ThemedToaster";
import { ThemeScript } from "@/components/theme/ThemeScript";
import { AppShell } from "@/components/theme/AppShell";
import { AuthNotice } from "@/components/auth/AuthNotice";

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#131722" },
  ],
};

export const metadata: Metadata = {
  title: "AquaPro — NSE Quant Terminal",
  description:
    "Unified NSE/BSE quant terminal powered by ChartDesk, DhanHQ v2, Kite, Google Gemini, and 8-layer capital protection.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="h-full antialiased" suppressHydrationWarning>
      <head>
        <ThemeScript />
      </head>
      <body className="min-h-full flex flex-col bg-background text-foreground">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[100] focus:rounded-[6px] focus:bg-primary focus:px-3 focus:py-1.5 focus:text-xs focus:font-semibold focus:text-primary-foreground"
        >
          Skip to main content
        </a>
        <ThemeProvider>
          <AppShell>
            <div id="main-content" className="contents">
              {children}
            </div>
          </AppShell>
          <ThemedToaster />
          <AuthNotice />
        </ThemeProvider>
      </body>
    </html>
  );
}
