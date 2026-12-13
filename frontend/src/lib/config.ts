/**
 * Bootstrap plumbing + mock-mode flag.
 *
 * The Tauri shell (Agent 0A) injects `window.__NOVEL_SUMMARY__` with the
 * sidecar's port + bearer token before the frontend loads. In Phase 0 there
 * is no sidecar, so everything runs on mock data instead.
 */

/**
 * Phase 1 Agent C flipped this to false: every operation is wired to the live
 * sidecar. Per-endpoint stub fallback lives in dataService (addNovel) until
 * Agent A's scraper lands — POST /api/novels still answers X-Stub: true.
 */
export const USE_MOCK_DATA = false;

/** Shape injected into `window` by the Tauri shell before the webview loads. */
export interface Bootstrap {
  port: number;
  token: string;
}

declare global {
  interface Window {
    __NOVEL_SUMMARY__?: Bootstrap;
  }
}

/**
 * Read the sidecar bootstrap info injected by the Tauri shell.
 * Null-safe: returns null when unset (plain browser / SSR / tests / Phase 0).
 */
export function getBootstrap(): Bootstrap | null {
  if (typeof window === 'undefined') return null;
  const bootstrap = window.__NOVEL_SUMMARY__;
  if (!bootstrap || typeof bootstrap.port !== 'number' || typeof bootstrap.token !== 'string') {
    return null;
  }
  return bootstrap;
}

/**
 * Custom DOM event name fired (by Phase 1 shell wiring) whenever the sidecar
 * connection state changes. `event.detail` is the new connected boolean.
 */
export const SIDECAR_STATUS_EVENT = 'sidecar-status';
