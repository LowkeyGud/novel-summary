# src-tauri/ — Tauri 2 shell (Rust)

## Rules
- No business logic. Spawn the sidecar, read the handshake, inject `window.__NOVEL_SUMMARY__`, kill the sidecar on quit.
- Do not add network calls, database access, or scraping to Rust.
- Run `cargo check --manifest-path src-tauri/Cargo.toml` after every change.
- The Tauri MCP bridge plugin is development-only; do not ship it in release builds.
- If a Tauri 2 API shape is uncertain, check `src-tauri/Cargo.lock` for the exact version before guessing.
