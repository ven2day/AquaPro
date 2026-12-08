import type { NextConfig } from "next";
import path from "node:path";

const extraDevOrigins = (process.env.NEXT_ALLOWED_DEV_ORIGINS || "")
  .split(",")
  .map((s) => s.trim())
  .filter(Boolean);

const nextConfig: NextConfig = {
  allowedDevOrigins: ["192.168.0.181", ...extraDevOrigins],
  turbopack: {
    root: path.resolve(__dirname),
  },
  // Public client configuration is frozen into the browser bundle at build
  // time by Next.js. Keeping this explicit also works with Turbopack, which
  // otherwise leaves dynamic process.env access unresolved in client chunks.
  env: {
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL || "",
  },
  async redirects() {
    return [
      { source: "/performance", destination: "/simulation?tab=strategies", permanent: false },
      { source: "/backtest", destination: "/simulation?tab=backtest", permanent: false },
      { source: "/history", destination: "/analysis?tab=history", permanent: false },
      { source: "/insights", destination: "/signals?tab=memory", permanent: false },
      { source: "/shadow-trades", destination: "/signals?tab=shadow", permanent: false },
      { source: "/verdict-calibration", destination: "/signals?tab=verdict", permanent: false },
      { source: "/confidence-calibration", destination: "/signals?tab=confidence", permanent: false },
      { source: "/memory-admin", destination: "/signals?tab=memory", permanent: false },
    ];
  },
};

export default nextConfig;
