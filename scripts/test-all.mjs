import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const lintOnly = process.argv.includes('--lint-only');

const venvPython = resolve(repoRoot, '.venv', 'Scripts', 'python.exe');
const pythonExe = existsSync(venvPython) ? venvPython : 'python';
const pnpmCmd = process.platform === 'win32' ? 'pnpm.cmd' : 'pnpm';

function run(label, cmd, args) {
  console.log(`\n=== ${label} ===`);
  const useCmdShim = process.platform === 'win32' && cmd.endsWith('.cmd');
  const finalCmd = useCmdShim ? 'cmd.exe' : cmd;
  const finalArgs = useCmdShim ? ['/c', cmd, ...args] : args;
  const res = spawnSync(finalCmd, finalArgs, {
    cwd: repoRoot,
    stdio: 'inherit',
  });
  if (res.status !== 0) {
    console.error(`FAILED: ${label} (exit ${res.status ?? 'null'})`);
    process.exit(res.status ?? 1);
  }
}

run('Python lint (ruff)', pythonExe, ['-m', 'ruff', 'check', 'sidecar/']);
run('Frontend lint (eslint)', pnpmCmd, ['--dir', 'frontend', 'lint']);
run('Frontend typecheck (tsc)', pnpmCmd, ['--dir', 'frontend', 'typecheck']);
run('Rust check (cargo check)', 'cargo', ['check', '--manifest-path', 'src-tauri/Cargo.toml']);

if (!lintOnly) {
  run('Python tests (pytest)', pythonExe, ['-m', 'pytest', 'sidecar/tests', '-q']);
  run('Frontend tests (vitest)', pnpmCmd, ['--dir', 'frontend', 'test']);
  run('Rust tests (cargo test)', 'cargo', ['test', '--manifest-path', 'src-tauri/Cargo.toml']);
}

console.log('\nALL CHECKS PASSED.');
