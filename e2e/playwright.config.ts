import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  timeout: 120_000,
  workers: 1,
  reporter: process.env.CI ? [["list"], ["github"]] : [["list"]],
  use: { baseURL: process.env.E2E_BASE_URL ?? "http://localhost:8081", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { browserName: "chromium", launchOptions: { args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] } } }],
});
