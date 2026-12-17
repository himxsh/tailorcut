import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

// Production: a static export into out/ (Cloudflare Pages / Workers static assets). The browser calls the
// Python API at NEXT_PUBLIC_API_URL. Dev: /api/* is proxied to `uv run tailorcut serve` (TAILORCUT_API_PROXY,
// default http://127.0.0.1:8000), so the default empty NEXT_PUBLIC_API_URL works same-origin.
export default function config(phase: string): NextConfig {
  if (phase === PHASE_DEVELOPMENT_SERVER) {
    const target = (process.env.TAILORCUT_API_PROXY || "http://127.0.0.1:8000").replace(/\/+$/, "");
    return {
      reactStrictMode: true,
      async rewrites() {
        return [{ source: "/api/:path*", destination: `${target}/api/:path*` }];
      },
    };
  }
  return { output: "export", reactStrictMode: true, poweredByHeader: false };
}

import('@opennextjs/cloudflare').then(m => m.initOpenNextCloudflareForDev());
