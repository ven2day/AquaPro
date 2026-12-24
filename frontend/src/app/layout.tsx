import type { Metadata } from "next";
import { JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { ThemeProvider } from "@/components/theme/ThemeProvider";
import { ThemedToaster } from "@/components/theme/ThemedToaster";
import { ThemeScript } from "@/components/theme/ThemeScript";
import { AppShell } from "@/components/theme/AppShell";
import { AuthNotice } from "@/components/auth/AuthNotice";

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "AquaPro — Quant Trading Terminal",
  description:
    "Unified NSE/BSE quant terminal powered by DhanHQ v2, Kite, Google Gemini, 20+ indicators, and 8-layer capital protection.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${jetbrainsMono.variable} h-full antialiased`}
      suppressHydrationWarning
    >
      <head>
        <ThemeScript />
      </head>
      <body className="min-h-full flex flex-col bg-background text-foreground">
        <ThemeProvider>
          <AppShell>{children}</AppShell>
          <ThemedToaster />
          <AuthNotice />
        </ThemeProvider>
      </body>
    </html>
  );
}
