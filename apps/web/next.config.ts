import path from "node:path";
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The browser only ever talks to WERA's own API routes (ARCHITECTURE §7.2 #11).
  poweredByHeader: false,
  devIndicators: { position: "bottom-right" },
  // The container image (Dockerfile at the repo root) runs `.next/standalone`: server.js plus only
  // the node_modules it traces. Traced from the repo root, so the pnpm workspace's hoisted packages
  // are included and server.js lands at `.next/standalone/apps/web/server.js`.
  output: "standalone",
  outputFileTracingRoot: path.join(__dirname, "../.."),
};

export default nextConfig;
