import type { NextConfig } from "next";

const extraDevOrigins = (process.env.NEXT_ALLOWED_DEV_ORIGINS || "")
  .split(",")
  .map((s) => s.trim())
  .filter(Boolean);

const nextConfig: NextConfig = {
  allowedDevOrigins: ["192.168.0.181", ...extraDevOrigins],
  // Public client configuration is frozen into the browser bundle at build
  // time by Next.js. Keeping this explicit also works with Turbopack, which
  // otherwise leaves dynamic process.env access unresolved in client chunks.
  env: {
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL || "",
  },
};

export default nextConfig;
