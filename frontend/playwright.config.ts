import path from "node:path";
import { defineConfig } from "@playwright/test";

// FD-063: real-browser critical-journey and responsiveness tests,
// against the real backend (FLASK_ENV=testing) and the real Vite dev
// server - never a mocked API layer, unlike src/integration/*.test.tsx.
// `channel: "chrome"` uses the machine's own installed Chrome rather
// than Playwright's bundled Chromium.
//
// Every spec creates its own unique user/organization per run, so
// re-running against a non-empty test database is safe.
//
// F-19: the tests start their OWN servers on ports nobody develops on,
// and never reuse whatever already listens there: reusing :5173/:5000
// meant a local run quietly wrote its test accounts into the
// developer's own database through their dev servers. The database
// must be named explicitly (E2E_DATABASE_URL) - a disposable test
// database, never one with data you want to keep.
const FRONTEND_PORT = Number(process.env.E2E_FRONTEND_PORT ?? 5175);
const API_PORT = Number(process.env.E2E_API_PORT ?? 5002);
const databaseUrl = process.env.E2E_DATABASE_URL;
if (!databaseUrl) {
  throw new Error(
    "Set E2E_DATABASE_URL to a disposable test database (postgresql+psycopg://...). The e2e tests create " +
      "users and organizations in it.",
  );
}
const python = process.env.E2E_PYTHON ?? (process.platform === "win32" ? ".venv/Scripts/python.exe" : "python");

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: 0,
  reporter: "list",
  use: {
    channel: "chrome",
    baseURL: `http://localhost:${FRONTEND_PORT}`,
  },
  webServer: [
    {
      command: `npm run dev -- --port ${FRONTEND_PORT} --strictPort`,
      url: `http://localhost:${FRONTEND_PORT}`,
      reuseExistingServer: false,
      timeout: 60_000,
      // vite.config.ts sends /api to this backend instead of :5000.
      env: { FLOWDESK_API_PROXY: `http://localhost:${API_PORT}` },
    },
    {
      command: `${python} -m flask --app wsgi run --port ${API_PORT}`,
      cwd: path.resolve(import.meta.dirname, "../backend"),
      url: `http://localhost:${API_PORT}/api/v1/health`,
      reuseExistingServer: false,
      timeout: 60_000,
      // Both names, so TestingConfig can't fall back to a DATABASE_URL
      // from a local .env.
      env: {
        FLASK_ENV: "testing",
        TEST_DATABASE_URL: databaseUrl,
        DATABASE_URL: databaseUrl,
        FRONTEND_ORIGIN: `http://localhost:${FRONTEND_PORT}`,
      },
    },
  ],
});
