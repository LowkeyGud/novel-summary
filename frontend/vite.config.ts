import { defineConfig, type PluginOption } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { visualizer } from 'rollup-plugin-visualizer';

// Tauri 2 frontend config.
// The dev server is expected to be opened inside the Tauri WebView (Agent 0A
// wires `devUrl` in tauri.conf.json to http://localhost:5173).

/**
 * dev:web bootstrap injection (scripts/dev-web.mjs).
 *
 * When NS_DEV_WEB_BOOTSTRAP=1 the UI runs in a plain browser instead of the
 * Tauri WebView, so nothing injects window.__NOVEL_SUMMARY__ for us. This
 * plugin adds a tiny blocking <script> to <head> carrying the sidecar
 * port + token that dev-web.mjs parsed from the frozen stdout handshake.
 * The tag is injected before the module script, so the bootstrap exists
 * before any app module executes (lib/config.ts reads it on the first API
 * call and SidecarGate polls it afterwards).
 */
function novelSummaryDevWebBootstrap(): PluginOption {
  return {
    name: 'novel-summary-dev-web-bootstrap',
    transformIndexHtml(html) {
      if (process.env.NS_DEV_WEB_BOOTSTRAP !== '1') return html;
      const port = Number(process.env.NS_DEV_WEB_SIDECAR_PORT ?? 0);
      const token = JSON.stringify(process.env.NS_DEV_WEB_SIDECAR_TOKEN ?? '');
      return {
        html,
        tags: [
          {
            tag: 'script',
            children: `window.__NOVEL_SUMMARY__={port:${port},token:${token}};`,
            injectTo: 'head',
          },
        ],
      };
    },
  };
}

/**
 * Bundle analysis (Task 5, docs/perf/BOOT.md): `NS_DEV_WEB_ANALYZE=1
 * pnpm --dir frontend build` writes an interactive treemap to
 * artifacts/bundle-stats.html.
 */
function bundleVisualizer(): PluginOption {
  return visualizer({
    filename: '../artifacts/bundle-stats.html',
    template: 'treemap',
    gzipSize: true,
    brotliSize: false,
  }) as PluginOption;
}

export default defineConfig({
  plugins: [react(), novelSummaryDevWebBootstrap(), bundleVisualizer()],
  // Keep build errors visible in the Tauri terminal instead of clearing it.
  clearScreen: false,
  // Only expose env vars explicitly prefixed with VITE_.
  envPrefix: ['VITE_'],
  build: {
    rollupOptions: {
      output: {
        /**
         * Vendor chunk splitting (boot speed, docs/perf/BOOT.md).
         *
         * Deliberately conservative: ONE vendor chunk for every node_modules
         * module except the reader stack (epubjs/react-reader and their
         * dependencies: jszip, xmldom, localforage, lit). Fine-grained
         * per-package chunks created import cycles under pnpm's .pnpm
         * layout (react ↔ react-remove-scroll) which crash module init.
         *
         * Effect: the entry carries app code only; `vendor` is one stable,
         * cacheable chunk; the heaviest dependency subtree (vendor-epub,
         * ~340 kB / 105 kB gzip) loads on demand with the lazy reader.
         */
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          const posix = id.replace(/\\/g, '/');
          if (
            posix.includes('/epubjs/') ||
            posix.includes('/react-reader/') ||
            posix.includes('/epub.js/') ||
            posix.includes('/localforage/') ||
            posix.includes('/jszip/') ||
            posix.includes('/xmldom/') ||
            posix.includes('/lit/')
          ) {
            return 'vendor-epub';
          }
          return 'vendor';
        },
      },
    },
  },
  server: {
    port: 5173,
    strictPort: true,
    watch: {
      // Never watch the Rust sidecar sources from the frontend dev server.
      // Patterns cover both the frontend-root-relative and repo-root-relative
      // spellings so the ignore works regardless of where vite is launched.
      ignored: ['src-tauri/**', '../src-tauri/**'],
    },
  },
  // Component tests (Phase 2-C): jsdom + a setup file that registers the
  // jest-dom matchers. Test files live next to the code they test (*.test.ts(x)).
  test: {
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
