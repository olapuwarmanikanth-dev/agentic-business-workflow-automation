import { defineConfig, devices } from "@playwright/test";
import { randomBytes } from "node:crypto";
import path from "node:path";

/**
 * End-to-end tests run the real FastAPI backend and the real background worker against a dedicated
 * database (E2E_DATABASE_URL), which global-setup wipes and re-seeds. Never point it at data you
 * want to keep. The LLM provider is the deterministic mock: no API key, no network.
 */
const backendDir = path.resolve(import.meta.dirname, "../backend");
const python =
  process.env.E2E_PYTHON ??
  path.join(backendDir, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
export const DEMO_PASSWORD = process.env.E2E_DEMO_PASSWORD ?? "e2e-demo-password";
const backendEnv = {
  DATABASE_URL: process.env.E2E_DATABASE_URL ?? "",
  DEMO_PASSWORD,
  JWT_SECRET: randomBytes(32).toString("hex"), // fresh per test run
  CORS_ORIGINS: '["http://localhost:5173"]',
  LLM_PROVIDER: "mock",
  WORKER_POLL_SECONDS: "0.5",
  LOGIN_RATE_LIMIT_PER_MINUTE: "100", // the suite signs in many times from one IP
};

export default defineConfig({
  testDir: "./e2e",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  globalSetup: "./e2e/global-setup.ts",
  use: { baseURL: "http://localhost:5173", trace: "retain-on-failure" },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } }, grepInvert: /@mobile/ },
    { name: "mobile", use: { ...devices["Pixel 7"] }, grep: /@mobile/ },
  ],
  webServer: [
    {
      command: `"${python}" -m uvicorn app.main:app --port 8000`,
      cwd: backendDir,
      url: "http://localhost:8000/ready",
      env: backendEnv,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      // The worker has no HTTP port; Playwright starts it and stops it with the others.
      command: `"${python}" -m app.cli worker`,
      cwd: backendDir,
      env: backendEnv,
      reuseExistingServer: false,
    },
    {
      command: "npm run dev -- --strictPort",
      url: "http://localhost:5173",
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});

export { backendDir, backendEnv, python };
