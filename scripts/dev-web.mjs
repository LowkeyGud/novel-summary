#!/usr/bin/env node
/**
 * `pnpm dev:web` — run the NovelSummary UI in a plain browser, no Tauri.
 *
 * Orchestrates the same bootstrap dance the Tauri shell does, but from
 * source and with dev-friendly knobs:
 *
 *   1. Spawns the Python sidecar FROM SOURCE (sidecar/main.py) with a
 *      dedicated NOVEL_SUMMARY_DATA_DIR (never your real app data).
 *   2. Parses the frozen stdout handshake line
 *      (NOVEL_SUMMARY_HANDSHAKE {"port":…,"token":…,"pid":…}).
 *   3. Starts the Vite dev server on a configurable port and injects
 *      window.__NOVEL_SUMMARY__ = {port, token} into index.html (via the
 *      vite plugin in frontend/vite.config.ts), so the React app talks to
 *      the sidecar exactly like inside the Tauri WebView.
 *
 * Configuration (env vars, all optional):
 *   NS_DEV_WEB_PORT         Vite/UI port            (default 1422)
 *   NS_DEV_WEB_DATA_DIR     Sidecar data dir        (default <repo>/.dev-web/data)
 *   NS_DEV_WEB_PYTHON       Python executable       (default <repo>/.venv/Scripts/python.exe,
 *                                                    falling back to `python` on PATH)
 *   NS_DEV_WEB_OPEN         "1" opens the browser   (default: just print the URL)
 *
 * Both children are killed when this process exits. The sidecar also watches
 * this process via NOVEL_SUMMARY_PARENT_PID and self-terminates if we die.
 *
 * Docs: docs/dev/DEV-WEB.md
 */
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const HANDSHAKE_PREFIX = 'NOVEL_SUMMARY_HANDSHAKE ';

const uiPort = Number(process.env.NS_DEV_WEB_PORT ?? 1422);
const dataDir =
  process.env.NS_DEV_WEB_DATA_DIR ?? path.join(REPO, '.dev-web', 'data');
const python =
  process.env.NS_DEV_WEB_PYTHON ??
  (process.platform === 'win32'
    ? path.join(REPO, '.venv', 'Scripts', 'python.exe')
    : path.join(REPO, '.venv', 'bin', 'python'));
const openBrowser = process.env.NS_DEV_WEB_OPEN === '1';

fs.mkdirSync(dataDir, { recursive: true });

function log(msg) {
  console.log(`[dev-web] ${msg}`);
}

function fail(msg) {
  console.error(`[dev-web] ${msg}`);
  process.exit(1);
}

// NS_DEV_WEB_PYTHON may be a bare command name resolved via PATH (CI
// sets `python`); only path-like values are existence-checked directly.
const pythonIsBareName = !/[\\/]/.test(python);
const pythonOk = pythonIsBareName
  ? spawnSync(python, ['--version']).status === 0
  : fs.existsSync(python);
if (!pythonOk) {
  fail(
    `Python interpreter not found: ${python}\n` +
      `Set NS_DEV_WEB_PYTHON to your NovelSummary .venv python and retry.`,
  );
}

/** Kill a process tree portably (taskkill /T for child trees on Windows). */
function killTree(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  if (process.platform === 'win32') {
    spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
      stdio: 'ignore',
      windowsHide: true,
    });
  } else {
    child.kill('SIGTERM');
  }
}

// --- 1) Sidecar from source -------------------------------------------------

const sidecarEnv = {
  ...process.env,
  NOVEL_SUMMARY_DATA_DIR: dataDir,
  NOVEL_SUMMARY_PARENT_PID: String(process.pid),
};

log(`sidecar data dir: ${dataDir}`);
const sidecar = spawn(python, [path.join(REPO, 'sidecar', 'main.py')], {
  cwd: REPO,
  env: sidecarEnv,
  stdio: ['ignore', 'pipe', 'inherit'],
});

// stdout carries ONLY the handshake line (frozen contract); stderr is piped
// straight through so uvicorn/sidecar errors stay visible in the terminal.
let handshakeBuf = '';
const handshake = await new Promise((resolve, reject) => {
  const timeout = setTimeout(
    () => reject(new Error('sidecar handshake timeout (20s)')),
    20_000,
  );
  sidecar.stdout.on('data', (chunk) => {
    handshakeBuf += chunk.toString();
    const nl = handshakeBuf.indexOf('\n');
    if (nl === -1) return; // handshake line not complete yet
    const line = handshakeBuf.slice(0, nl);
    if (!line.startsWith(HANDSHAKE_PREFIX)) return;
    clearTimeout(timeout);
    try {
      resolve(JSON.parse(line.slice(HANDSHAKE_PREFIX.length)));
    } catch (err) {
      reject(new Error(`malformed handshake: ${String(err)}`));
    }
  });
  sidecar.on('exit', (code) =>
    reject(new Error(`sidecar exited before handshake (code ${code})`)),
  );
  sidecar.on('error', reject);
});

log(`sidecar ready on 127.0.0.1:${handshake.port} (pid ${handshake.pid})`);
fs.writeFileSync(
  path.join(dataDir, 'handshake.json'),
  JSON.stringify(handshake, null, 2),
  'utf-8',
);
sidecar.stdout.removeAllListeners('data');

// --- 2) Vite dev server with the bootstrap injected -------------------------

const viteJs = path.join(REPO, 'frontend', 'node_modules', 'vite', 'bin', 'vite.js');
if (!fs.existsSync(viteJs)) {
  killTree(sidecar);
  fail(`vite not installed at ${viteJs} — run "pnpm install" first.`);
}

const vite = spawn(
  process.execPath,
  [viteJs, '--port', String(uiPort), '--strictPort'],
  {
    cwd: path.join(REPO, 'frontend'),
    env: {
      ...process.env,
      NS_DEV_WEB_BOOTSTRAP: '1',
      NS_DEV_WEB_SIDECAR_PORT: String(handshake.port),
      NS_DEV_WEB_SIDECAR_TOKEN: String(handshake.token),
      // --port already overrides the config file; FORCE_* kept for clarity.
    },
    stdio: 'inherit',
  },
);

const url = `http://localhost:${uiPort}/`;
log(`UI ready at ${url}`);
if (openBrowser) {
  const opener =
    process.platform === 'win32' ? 'cmd' : process.platform === 'darwin' ? 'open' : 'xdg-open';
  const args = process.platform === 'win32' ? ['/c', 'start', '', url] : [url];
  spawn(opener, args, { stdio: 'ignore', detached: true }).unref();
}

// --- 3) Teardown ------------------------------------------------------------

let shuttingDown = false;
function shutdown(exitCode = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  killTree(vite);
  killTree(sidecar);
  process.exit(exitCode);
}

process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));
process.on('exit', () => {
  killTree(vite);
  killTree(sidecar);
});

vite.on('exit', (code) => {
  log(`vite exited (code ${code}) — stopping sidecar`);
  killTree(sidecar);
  process.exit(code ?? 0);
});
sidecar.on('exit', (code) => {
  log(`sidecar exited (code ${code}) — stopping vite`);
  killTree(vite);
  process.exit(1);
});
