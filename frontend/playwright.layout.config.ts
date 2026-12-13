import { defineConfig } from '@playwright/test';

const UI_PORT = Number(process.env.NS_DEV_WEB_PORT ?? 1422);

export default defineConfig({
  testDir: './tests/layout-matrix',
  outputDir: '../../artifacts/layout-matrix/test-results',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: `http://localhost:${UI_PORT}`,
    viewport: { width: 1280, height: 900 },
    channel: process.env.NS_DEV_WEB_BROWSER_CHANNEL ?? 'msedge',
    headless: true,
    screenshot: 'off',
    trace: 'retain-on-failure',
    actionTimeout: 10_000,
    navigationTimeout: 20_000,
  },
  webServer: {
    command: 'node tests/dev-web-harness.mjs',
    url: `http://localhost:${UI_PORT}/`,
    reuseExistingServer: !process.env.CI,
    timeout: 150_000,
    stdout: 'pipe',
    stderr: 'pipe',
  },
});
