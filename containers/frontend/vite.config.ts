import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development, the app calls relative /api/... URLs and Vite forwards them
// to the API. Point VITE_API_PROXY at another API instance if needed.
// This proxy adds no X-API-Key header, which a deployed API requires (HTTP 401 without it); the review app's nginx
// adds it. To use the deployed data, point VITE_API_PROXY at the deployed review app, not at the API (README).
const apiTarget = process.env.VITE_API_PROXY || "http://localhost:9000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: apiTarget, changeOrigin: true } },
  },
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    // Playwright's system tests (npm run e2e) need the running app.
    exclude: ["e2e/**", "node_modules/**"],
  },
});
