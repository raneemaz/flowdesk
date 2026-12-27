import path from "node:path";
import { defineConfig, loadEnv, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Content-Security-Policy for the built app, injected as a <meta> tag so
// it can name the API's origin (VITE_API_BASE_URL), which differs per
// deployment. Build-only: the dev server relies on inline scripts for hot
// reload. frame-ancestors can't be set from a <meta> tag, so vercel.json
// sends it (with the other security headers) as a real header.
function contentSecurityPolicy(mode: string): Plugin {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  const apiOrigin = env.VITE_API_BASE_URL?.startsWith("http") ? new URL(env.VITE_API_BASE_URL).origin : "";
  // Error reports (F-05) go to the Sentry project's own ingest host.
  const sentryOrigin = env.VITE_SENTRY_DSN ? new URL(env.VITE_SENTRY_DSN).origin : "";
  const policy = [
    "default-src 'self'",
    // Cloudflare Turnstile (sign-in bot check) and Web Analytics beacon.
    "script-src 'self' https://challenges.cloudflare.com https://static.cloudflareinsights.com",
    "frame-src https://challenges.cloudflare.com",
    "connect-src 'self' https://cloudflareinsights.com" +
      (apiOrigin ? ` ${apiOrigin}` : "") +
      (sentryOrigin ? ` ${sentryOrigin}` : ""),
    // Inline style attributes (charts, progress bars) need 'unsafe-inline';
    // styles can't run code, scripts stay locked down above.
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https:",
    "font-src 'self' data:",
    "media-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ].join("; ");
  return {
    name: "flowdesk-csp",
    apply: "build",
    transformIndexHtml: () => [
      { tag: "meta", attrs: { "http-equiv": "Content-Security-Policy", content: policy }, injectTo: "head-prepend" },
    ],
  };
}

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss(), contentSecurityPolicy(mode)],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  server: {
    proxy: {
      // Makes every API call same-origin from the browser's point of
      // view (see src/api/client.ts for why that matters for the
      // session cookie) instead of requiring CORS-with-credentials on
      // the backend for local dev.
      "/api": {
        // FLOWDESK_API_PROXY lets the e2e tests point their own dev
        // server at their own backend (playwright.config.ts, F-19).
        target: process.env.FLOWDESK_API_PROXY ?? "http://localhost:5000",
        changeOrigin: true,
      },
    },
  },
}));
