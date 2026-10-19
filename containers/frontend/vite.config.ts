import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development, the app calls relative /api/... URLs and Vite forwards them
// to the API. Point VITE_API_PROXY at another API instance if needed.
const apiTarget = process.env.VITE_API_PROXY || "http://localhost:9000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: apiTarget, changeOrigin: true } },
  },
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
