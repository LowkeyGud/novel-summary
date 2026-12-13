# Contributing to NovelSummary

Thanks for your interest in contributing. This document covers the local
setup and the rules that keep the codebase coherent. For user-facing docs,
see `README.md` and `docs/user-guide/`.

## Prerequisites

Windows 10/11 with:

- Rust (stable, MSVC toolchain) + Visual Studio Build Tools with the
  "Desktop development with C++" workload
- Node.js 20+ and pnpm (`corepack enable pnpm`)
- Python 3.12+
- Microsoft Edge or Chrome (browser automation drives your installed
  browser; this project never downloads a browser — never run
  `playwright install`)

Full instructions are in the "Windows 10 prerequisites" section of
`README.md`.

## Setup and development

```powershell
pnpm install                                                    # workspace deps
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build-sidecar.ps1
pnpm tauri dev                                                  # dev app
pnpm dev:web                                                    # web-only dev (mock/live)
```

## Verification (run before opening a PR)

```powershell
pnpm verify:ui      # frontend typecheck + lint + vitest + a11y + layout
pnpm verify:all     # sidecar pytest + cargo + frontend (full suite)
.venv/Scripts/python.exe -m pytest sidecar/tests -q   # sidecar tests only
cargo check --manifest-path src-tauri/Cargo.toml      # Rust shell only
```

## Architecture rules that differ from defaults

- `contracts/` holds frozen schemas (`entities.py`, `entities.ts`,
  `api-v1.yaml`). Changes are **additive only** and must land in all three
  files in the same commit.
- `chapters.error_code` is frozen to exactly four values:
  `EXTRACT_EMPTY`, `EXTRACT_TIMEOUT`, `VALIDATION_LENGTH`,
  `VALIDATION_ERROR_MARKER`. Never add a fifth.
- The summarizer never hardcodes provider selectors; it reads
  `summarizer.provider` from the settings table.
- Browser automation (Playwright against the system Edge/Chrome) is
  **headed by default**. Headless modes trigger bot checks on AI chat
  sites and are not a supported optimization. Never bypass CAPTCHAs or
  rate limits — pause and log instead.
- Sidecar stdout carries ONLY the `NOVEL_SUMMARY_HANDSHAKE` line. Log to
  stderr or files, never to stdout.
- `POST /api/jobs` persists only; execution belongs to
  `sidecar/jobs/runner.py`.
- `frontend/src/lib/dataService.ts` is the only mock/live data switch.
- The Rust shell (`src-tauri/`) is a thin launcher: no business logic, no
  database access, no network calls beyond the sidecar handshake/health
  check. The optional Tauri MCP bridge is a dev-only Cargo feature
  (`mcp`) and is never shipped in release builds.

## Commits

Conventional Commits on `main`: `type(scope): subject`, imperative
subject, body explains *why*. One logical change per commit, with its
tests in the same commit. Never commit a failing test suite, generated
artifacts, `.env`/keys, or local app data (`%APPDATA%\NovelSummary\`).

## Support

Usage questions and bug reports go to GitHub Issues. Please include the
redacted diagnostics bundle (Settings → Diagnostics & logs) and your
NovelSummary version.
