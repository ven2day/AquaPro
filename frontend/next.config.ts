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
      // Consolidated routes (flattened single-hop HTTP redirects — zero client JS flash)
      { source: "/", destination: "/terminal", permanent: false },
      { source: "/performance", destination: "/simulation?tab=strategies", permanent: false },
      { source: "/backtest", destination: "/simulation?tab=backtest", permanent: false },
      { source: "/history", destination: "/predictor?tab=debate", permanent: false },
      { source: "/insights", destination: "/simulation?tab=calibration", permanent: false },
      { source: "/shadow-trades", destination: "/simulation?tab=calibration", permanent: false },
      { source: "/verdict-calibration", destination: "/simulation?tab=calibration", permanent: false },
      { source: "/confidence-calibration", destination: "/simulation?tab=calibration", permanent: false },
      { source: "/memory-admin", destination: "/simulation?tab=calibration", permanent: false },
      { source: "/scanner", destination: "/recommendations?tab=scanner", permanent: false },
      { source: "/signals", destination: "/simulation?tab=calibration", permanent: false },
      { source: "/strategies", destination: "/recommendations?tab=signals", permanent: false },
      { source: "/strategies/cyclical", destination: "/sectors?tab=seasonality", permanent: false },
      { source: "/strategies/support-resistance", destination: "/recommendations?tab=sr", permanent: false },
      { source: "/strategies/quant-lab", destination: "/sectors?tab=quant_lab", permanent: false },
      { source: "/orderblocks", destination: "/recommendations?tab=orderblocks", permanent: false },
      { source: "/support-resistance", destination: "/recommendations?tab=sr", permanent: false },
      { source: "/universes", destination: "/sectors?tab=watchlists", permanent: false },
      { source: "/universes/swingers", destination: "/sectors?tab=watchlists", permanent: false },
      { source: "/universes/swing-history", destination: "/predictor?tab=all_models", permanent: false },
      { source: "/predictor/accuracy", destination: "/predictor?tab=all_models", permanent: false },
      { source: "/futprint", destination: "/footprint", permanent: false },
    ];
  },
};

export default nextConfig;
