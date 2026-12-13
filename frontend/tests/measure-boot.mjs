/**
 * Boot performance measurement (Track C Round 1, Task 5).
 *
 * Serves the PRODUCTION build (`vite preview`) with the same sidecar +
 * bootstrap injection dev:web uses, opens it in the system browser
 * (WebView2-equivalent Chromium) and reports, per run:
 *   - FCP  (first-contentful-paint)
 *   - LCP  (largest-contentful-paint via PerformanceObserver)
 *   - app-ready mark (`performance.mark('ns-app-ready')` — App mounted and
 *     its first effects ran)
 *   - load end (navigation loadEventEnd)
 *
 * Usage:
 *   node tests/measure-boot.mjs [--runs 5]
 *
 * Results print as JSON on stdout. The sidecar/preview processes are torn
 * down on exit. Numbers feed docs/perf/BOOT.md.
 */
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.resolve(HERE, '..');
const REPO = path.resolve(FRONTEND, '..');

const runs = Number(process.argv.includes('--runs') ? process.argv[process.argv.indexOf('--runs') + 1] : 5);
const uiPort = Number(process.env.NS_DEV_WEB_PORT ?? 1423);
const dataDir = process.env.NS_DEV_WEB_DATA_DIR ?? path.join(REPO, '.dev-web', 'data');
const python =
  process.env.NS_DEV_WEB_PYTHON ??
  (process.platform === 'win32'
    ? path.join(REPO, '.venv', 'Scripts', 'python.exe')
    : path.join(REPO, '.venv', 'bin', 'python'));

fs.mkdirSync(dataDir, { recursive: true });

function killTree(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  if (process.platform === 'win32') {
    spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
  } else {
    child.kill('SIGTERM');
  }
}

const sidecar = spawn(python, [path.join(REPO, 'sidecar', 'main.py')], {
  cwd: REPO,
  env: {
    ...process.env,
    NOVEL_SUMMARY_DATA_DIR: dataDir,
    NOVEL_SUMMARY_PARENT_PID: String(process.pid),
  },
  stdio: ['ignore', 'pipe', 'inherit'],
});

const handshake = await new Promise((resolve, reject) => {
  const t = setTimeout(() => reject(new Error('handshake timeout')), 20_000);
  let buf = '';
  sidecar.stdout.on('data', (c) => {
    buf += c.toString();
    const nl = buf.indexOf('\n');
    if (nl === -1) return;
    const line = buf.slice(0, nl);
    if (!line.startsWith('NOVEL_SUMMARY_HANDSHAKE ')) return;
    clearTimeout(t);
    resolve(JSON.parse(line.slice('NOVEL_SUMMARY_HANDSHAKE '.length)));
  });
  sidecar.on('exit', (c) => reject(new Error(`sidecar exited (${c})`)));
});
sidecar.stdout.removeAllListeners('data');

const { chromium } = await import('@playwright/test');
const browser = await chromium.launch({ channel: process.env.NS_DEV_WEB_BROWSER_CHANNEL ?? 'msedge' });

// Static dist server with runtime bootstrap injection. vite preview does
// not apply transformIndexHtml, and the built page cannot carry a dynamic
// port/token — so mirror what the Tauri shell does natively: inject
// window.__NOVEL_SUMMARY__ into index.html as it is served.
const DIST = path.join(FRONTEND, 'dist');
const MIME = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.json': 'application/json',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
};
const server = http.createServer((req, res) => {
  const urlPath = decodeURIComponent((req.url ?? '/').split('?')[0]);
  let filePath = path.join(DIST, urlPath === '/' ? 'index.html' : urlPath);
  if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
    filePath = path.join(DIST, 'index.html'); // SPA fallback
  }
  const ext = path.extname(filePath).toLowerCase();
  if (ext === '.html') {
    let html = fs.readFileSync(filePath, 'utf-8');
    html = html.replace(
      '</head>',
      `<script>window.__NOVEL_SUMMARY__={port:${handshake.port},token:${JSON.stringify(handshake.token)}};</script>\n  </head>`,
    );
    res.writeHead(200, { 'content-type': MIME['.html'], 'cache-control': 'no-store' });
    res.end(html);
    return;
  }
  // Hashed assets are immutable — let the WebView cache them like it would
  // against the packaged app (no-store here would measure disk, not boot).
  res.writeHead(200, {
    'content-type': MIME[ext] ?? 'application/octet-stream',
    'cache-control': 'public, max-age=3600, immutable',
  });
  fs.createReadStream(filePath).pipe(res);
});
await new Promise((resolve) => server.listen(uiPort, '127.0.0.1', resolve));

const results = [];
try {
  // Warm-up run: first access of freshly built files can hit real-time
  // disk scanning; it is not representative of a packaged-app launch, so
  // one extra run warms the OS file cache and is excluded from the median.
  const totalRuns = runs + 1;
  for (let i = 0; i < totalRuns; i++) {
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();
    await page.addInitScript((t) => {
      window.localStorage.setItem('ns.theme', t);
      window.localStorage.setItem('ns.onboarding_completed', 'true');
      window.localStorage.setItem('ns.app.open-reader-on-launch', 'false');
    }, 'dark');

    const started = Date.now();
    await page.goto(`http://localhost:${uiPort}/`, { waitUntil: 'domcontentloaded' });
    // App interactive = the shell rendered its Library heading.
    await page.getByRole('heading', { level: 1, name: 'Library' }).waitFor({ timeout: 60_000 });
    const interactiveWall = Date.now() - started;

    const marks = await page.evaluate(() => {
      const nav = performance.getEntriesByType('navigation')[0];
      const fcp = performance.getEntriesByName('first-contentful-paint')[0];
      return {
        fcpMs: fcp ? Math.round(fcp.startTime) : null,
        domContentLoadedMs: Math.round(nav.domContentLoadedEventEnd),
        loadEventMs: Math.round(nav.loadEventEnd),
        appReadyMs: null, // filled below
      };
    });

    // ns-app-ready is recorded by the app; also verify the marker exists.
    const appReady = await page.evaluate(() => {
      const marks = performance.getEntriesByName('ns-app-ready');
      return marks.length ? Math.round(marks[0].startTime) : null;
    });

    // LCP needs the observer to have flushed; read via a tiny poll.
    const lcp = await page.evaluate(
      () =>
        new Promise((resolve) => {
          const po = new PerformanceObserver((list) => {
            const entries = list.getEntries();
            if (entries.length) resolve(Math.round(entries.at(-1).startTime));
          });
          po.observe({ type: 'largest-contentful-paint', buffered: true });
          setTimeout(() => resolve(null), 1500);
        }),
    );

    results.push({ run: i, fcpMs: marks.fcpMs, lcpMs: lcp, appReadyMs: appReady, loadEventMs: marks.loadEventMs, libraryVisibleWallMs: interactiveWall });
    await context.close();
  }
} finally {
  await browser.close();
  server.close();
  killTree(sidecar);
}

const median = (arr) => {
  const s = [...arr].sort((a, b) => a - b);
  return s[Math.floor(s.length / 2)];
};
const summary = {
  runs,
  note: 'run 0 is a warm-up (excluded); medians over the remaining runs',
  median: {
    fcpMs: median(results.slice(1).map((r) => r.fcpMs)),
    lcpMs: median(results.slice(1).map((r) => r.lcpMs)),
    appReadyMs: median(results.slice(1).map((r) => r.appReadyMs)),
    libraryVisibleWallMs: median(results.slice(1).map((r) => r.libraryVisibleWallMs)),
  },
  all: results,
};
console.log(JSON.stringify(summary, null, 2));
process.exit(0);
