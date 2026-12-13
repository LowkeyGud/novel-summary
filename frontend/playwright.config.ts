import { defineConfig } from '@playwright/test';

/**
 * Theme/contrast matrix (Track C Round 1): real-browser axe scans of every
 * view and key dialog in each theme, against `pnpm dev:web`.
 *
 * - Runs against the SYSTEM Edge/Chrome via `channel` — the project never
 *   downloads browsers (`playwright install` is forbidden).
 * - The webServer boots the sidecar from source + Vite via the dev-web
 *   harness and seeds demo content (sample novel, jobs, export).
 * - Serial workers: one shared sidecar + one seeded SQLite DB.
 */
const UI_PORT = Number(process.env.NS_DEV_WEB_PORT ?? 1422);

export default defineConfig({
  testDir: './tests/theme-matrix',
  outputDir: '../../artifacts/theme-matrix/test-results',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: `http://localhost:${UI_PORT}`,
    viewport: { width: 1280, height: 800 },
    // System browser only — never download Chromium.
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
