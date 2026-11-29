import { defineConfig, devices } from "@playwright/test";

// System tests: a real browser drives the review app that `scripts/app.sh up` starts (nginx on :3000 in front of the
// API). `scripts/check.sh e2e` starts the app, runs these tests in Playwright's container and stops the app again.
// PLAYWRIGHT_BASE_URL points them at another address (check.sh uses the Compose service, http://frontend).
export default defineConfig({
  testDir: "e2e",
  // The tests share one review log, so they run one at a time, in file order.
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: [["list"], ["junit", { outputFile: "test-results/e2e-report.xml" }], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
