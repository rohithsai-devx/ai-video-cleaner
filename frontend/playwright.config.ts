import { defineConfig } from "@playwright/test";

const externalUrl = process.env.STEPWISE_E2E_BASE_URL;
const baseURL = externalUrl ?? "http://localhost:3000";

export default defineConfig({
  testDir: "e2e",
  use: { baseURL },
  webServer: externalUrl
    ? undefined
    : { command: "npm run dev", url: baseURL, reuseExistingServer: true },
});
