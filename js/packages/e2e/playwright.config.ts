import { defineConfig, devices } from "@playwright/test";
import { API_URL, APP_URL, PROVIDER_URL } from "./tests/urls";

const ci = !!process.env.CI;

/**
 * Real browser, real web app build, real API and database; only Cognito and Razorpay are stand-ins
 * (stub/server.mjs). Needs Postgres from `docker compose up -d` and `npm run build -w @tsp/web-app`.
 * PW_CHROMIUM_PATH points at a Chromium of your own where Playwright's download is not possible.
 */
export default defineConfig({
  testDir: "tests",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: true,
  workers: ci ? 2 : undefined,
  retries: ci ? 1 : 0,
  forbidOnly: ci,
  reporter: ci ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: APP_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    launchOptions: process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {},
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      // A fresh database each run; migrations and plans as the API image applies them.
      command: "uv run python ../js/packages/e2e/stub/api.py",
      cwd: "../../../python",
      url: `${API_URL}/api/health`,
      timeout: 180_000,
      reuseExistingServer: !ci,
    },
    {
      command: "node stub/server.mjs",
      url: `${PROVIDER_URL}/health`,
      reuseExistingServer: !ci,
    },
  ],
});
