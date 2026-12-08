import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { ThemeProvider } from "@/components/theme/ThemeProvider";
import { ThemedToaster } from "@/components/theme/ThemedToaster";
import { ThemeScript } from "@/components/theme/ThemeScript";
import { AppShell } from "@/components/theme/AppShell";
import { AuthNotice } from "@/components/auth/AuthNotice";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "AquaPro — AI Trading & Capital Protection",
  description:
    "Unified NSE/BSE trading intelligence powered by DhanHQ v2, Google Gemini, 20+ indicators, and 8-layer capital protection.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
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
