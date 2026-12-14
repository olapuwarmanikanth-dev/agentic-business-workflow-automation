import { execFileSync } from "node:child_process";
import { backendDir, backendEnv, python } from "../playwright.config";

export default function globalSetup() {
  if (!backendEnv.DATABASE_URL || !/e2e/.test(backendEnv.DATABASE_URL.split("/").pop() ?? "")) {
    throw new Error("Set E2E_DATABASE_URL to a dedicated database whose name contains 'e2e'.");
  }
  execFileSync(python, ["-m", "app.cli", "reset-db", "--yes"], {
    cwd: backendDir,
    env: { ...process.env, ...backendEnv },
    stdio: "inherit",
  });
}
