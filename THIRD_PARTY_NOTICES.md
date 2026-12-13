# Third-party notices

NovelSummary itself is MIT-licensed (see `LICENSE`). It builds on the
following third-party software and assets, each under its own license.
This file is a summary for convenience — the license text in the
respective upstream package/release is authoritative.

## Bundled via npm packages

| Component | License |
|---|---|
| `@fontsource/atkinson-hyperlegible` (Atkinson Hyperlegible font) | SIL Open Font License 1.1 |
| `@fontsource/literata` (Literata font) | SIL Open Font License 1.1 |
| `epubjs` | BSD 3-Clause |
| `react-reader` | MIT |
| `react`, `zustand`, `i18next`, `@tanstack/react-query`, `@radix-ui/*`, `lucide-react` and other frontend dependencies | MIT / ISC / BSD — see each package in `pnpm-lock.yaml` |

## Rust crates (Tauri shell)

Tauri 2, `tauri-plugin-shell`, `tauri-plugin-notification`,
`tauri-plugin-updater`, `tauri-plugin-process`, `serde`, `serde_json`
and their transitive dependencies are MIT/Apache-2.0 (dual-licensed
upstream). See `src-tauri/Cargo.lock` for the exact versions. The
optional `tauri-plugin-mcp-bridge` crate is development-only and is not
included in release builds.

## Python sidecar

FastAPI, uvicorn, Playwright, Pydantic, BeautifulSoup4/lxml, sherpa-onnx,
kokoro-onnx and other entries in `sidecar/requirements.txt` remain under
their upstream licenses (mostly BSD/MIT/Apache-2.0).

## Models downloaded at runtime (not redistributed)

Neural TTS voices are **downloaded at first use from their upstream
releases** and are not bundled with, or redistributed by, this
repository:

- Kokoro-82M models via the `kokoro-onnx` project releases
  (upstream: Apache-2.0)
- Piper voice packs via the sherpa-onnx model releases
  (sherpa-onnx: Apache-2.0; individual voice packs carry their own
  upstream terms)

If you redistribute model files, check the license of the specific
upstream release you took them from.

## Browser

NovelSummary never bundles or downloads a browser. Automation and PDF
export drive the system Microsoft Edge or Chrome installed on the user's
machine (Playwright `channel="msedge"`/`"chrome"`).
