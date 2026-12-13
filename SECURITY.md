# Security policy

## Supported versions

| Version | Supported |
|---|---|
| Latest release on GitHub Releases | Yes |
| Older releases | No — upgrade before reporting |

## Reporting a vulnerability

Please report vulnerabilities privately via GitHub:

**Security → Report a vulnerability**
https://github.com/LowkeyGud/novel-summary/security/advisories/new

Do not open a public issue for security problems. NovelSummary is a solo-
maintained project; expect an acknowledgement within a few days, and a
fix or mitigation plan after triage. There is no bug bounty program.

Please include:

- NovelSummary version and Windows version
- The affected component (Tauri shell, Python sidecar API, reader,
  exporter, TTS, …) and what an attacker-controlled input would be
- Steps to reproduce, and the impact you observed

## Security model notes

A few invariants are worth knowing when assessing reports:

- The Python sidecar binds to `127.0.0.1` on an ephemeral port and
  requires an `Authorization: Bearer <token>` header on every route
  except health checks. The token is generated per launch and compared
  in constant time.
- The Tauri shell injects that token into the WebView via
  `window.__NOVEL_SUMMARY__`; `withGlobalTauri` is `false` in release
  builds, and the WebView CSP allows only `'self'` scripts plus
  loopback connections.
- All application data lives under `%APPDATA%\NovelSummary\` (override
  with `NOVEL_SUMMARY_DATA_DIR`). Browser profiles for the scraper and
  AI-site automation (`scraper-profile\`, `ai-profile\`) may contain
  logged-in sessions — treat that directory as sensitive and never
  commit or share it.
- "Copy diagnostics" output is redacted (tokens/settings masked), but
  review it before posting publicly anyway.
