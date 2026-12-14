/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.WEB_PORT ?? 5173),
    // In development the API runs on :8000 (override with API_PORT); the proxy avoids CORS and keeps one origin.
    proxy: { "/api": `http://localhost:${process.env.API_PORT ?? 8000}` },
  },
  build: { chunkSizeWarningLimit: 1200 },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"], // e2e/ belongs to Playwright
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
