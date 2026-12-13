/**
 * Playwright webServer wrapper around `scripts/dev-web.mjs`.
 *
 * Seeds the dev data dir with demo content (theme matrix needs populated
 * views) using the sidecar's own repository layer, then delegates to
 * dev-web.mjs (sidecar from source + Vite + bootstrap injection).
 *
 * Env: same knobs as dev-web.mjs (NS_DEV_WEB_PORT, NS_DEV_WEB_PYTHON,
 * NS_DEV_WEB_DATA_DIR). Seed is skipped when no Python interpreter is
 * available — the matrix then runs against an empty library instead.
 */
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');

const dataDir =
  process.env.NS_DEV_WEB_DATA_DIR ?? path.join(REPO, '.dev-web', 'data');
const python =
  process.env.NS_DEV_WEB_PYTHON ??
  (process.platform === 'win32'
    ? path.join(REPO, '.venv', 'Scripts', 'python.exe')
    : path.join(REPO, '.venv', 'bin', 'python'));

// 1) Seed (idempotent) — best effort, never blocks UI-only runs.
// NS_DEV_WEB_PYTHON may be a bare command name resolved via PATH (CI
// sets `python`); only path-like values are existence-checked directly.
const pythonOk = /[\\/]/.test(python)
  ? fs.existsSync(python)
  : spawnSync(python, ['--version']).status === 0;
if (pythonOk) {
  const seeded = spawnSync(
    python,
    [path.join(HERE, 'seed-dev-db.py')],
    {
      env: { ...process.env, NOVEL_SUMMARY_DATA_DIR: dataDir },
      stdio: 'inherit',
    },
  );
  if (seeded.status !== 0) {
    console.error('[theme-matrix] seed failed — continuing with empty library');
  }
} else {
  console.warn(
    `[theme-matrix] python not found (${python}) — running without seed data`,
  );
}

// 2) Delegate to dev-web.mjs (sidecar + vite + bootstrap injection).
const child = spawn(process.execPath, [path.join(REPO, 'scripts', 'dev-web.mjs')], {
  stdio: 'inherit',
  env: process.env,
});
for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => child.kill(sig));
}
child.on('exit', (code) => process.exit(code ?? 0));
