import { defineConfig } from "@playwright/test"

export default defineConfig({
  testDir: "./e2e/regression",
  testMatch: ["moss-chat-stream.spec.ts", "halo-preview.spec.ts"],
  timeout: 35000,
  workers: 1,
  outputDir: "/tmp/opencode-halo-e2e-results",
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL,
    launchOptions: { executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" },
    viewport: { width: 1440, height: 900 },
    reducedMotion: "reduce",
  },
})
