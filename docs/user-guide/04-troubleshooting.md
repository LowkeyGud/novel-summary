# Troubleshooting

This page lists every error code the app can surface, what causes it, and the exact fix. Codes
appear in three places: the job's log drawer (Queue, "View job logs"), the chapter table's error
badges on the novel page, and the Failed Chapters panel.

Two families exist:

1. **Run-level codes** (`login_required`, `quota_exceeded`, …) — describe why the AI automation
   paused or failed. They are stable strings, safe to search for.
2. **Chapter-level codes** (`EXTRACT_EMPTY`, …) — a frozen vocabulary stored on the chapter row
   itself; the run-level code that caused it is kept in the chapter's error message as a prefix,
   e.g. `selectors_stale: no configured 'input' selector matched`.

## Run-level codes (AI automation)

These appear when a job pauses or fails. The five most common codes have fixed human messages
shown in the app's Failed Chapters panel (quoted verbatim below); the remaining rows describe
the code's meaning and remediation in the same style.

| Code | Message | Why it happens | What to do |
| --- | --- | --- | --- |
| `login_required` | "Your AI site requires sign-in. Open the site in the browser, sign in, then resume." | The AI site is **actually showing** a login wall or a Log in / Sign in control with no usable composer. A page that is still loading is never reported this way. | Sign in inside the app's browser window — the tab that needs you is left open (the session persists in the AI profile) — then resume the job. |
| `captcha_required` | "A CAPTCHA appeared. Solve it manually in the browser, then resume." | The site showed a CAPTCHA. The app never solves CAPTCHAs and trips the circuit breaker immediately. | Solve it in the visible browser window, then resume. |
| `selectors_stale` | "The AI site layout changed. Run the selector doctor and update the selectors in Settings." | A required selector (`input` or `response_container`) matched nothing — the site redesigned **or** the client-rendered page never finished loading (no composer after ~20 s, one reload attempted). The second case is **not** a sign-in problem. | Run the selector doctor (Settings). If its screenshot shows a loading skeleton, check the URL/network/profile; if it shows the real page, open the saved HTML artifacts, fix the selectors JSON, run the doctor again until it reports `ready`, then retry. |
| `quota_exceeded` | "limit banner detected — …" | A limit/cooldown banner was **confirmed**: matched inside a `limit_regions` element (never page-wide text — the pasted chapter and the AI's reply are excluded) with word-boundary markers **and** corroboration (composer disabled, a modal dialog, or no output growth). The job timeline carries the evidence: a `limit_banner` step with the matched selector, a 200-char snippet and a screenshot. | Check the evidence in the job's log drawer. If the banner was a false alarm, use **Ignore pattern and resume** in the AI usage panel (`POST /api/summarizer/false-alarm`) — it adds the marker to `quota_detect.ignore_patterns` and resumes in one click. A real daily cap: resume tomorrow. The per-provider `treat_limit_as_fatal` toggle can downgrade confirmed banners to retryable chapter failures instead of pauses. |
| `circuit_open` | "Paused after 3 consecutive failures. Fix the cause, then resume." | The circuit breaker opened after 3 consecutive failed chapters, or after a single CAPTCHA/block. | Look at the preceding log lines for the real cause, fix it, then resume. A fresh job run also starts a fresh guard. |
| `access_blocked` | The AI site showed a block or rate-limit wall. | The site is refusing automation (rate-limit interstitial, IP block). | Stop and wait (hours, not minutes), clear the block in a normal browser session if the site offers one, then resume. Treated like a CAPTCHA: the run pauses immediately. |
| `timeout` | The AI answer did not finish in time. | Neither completion signal fired within 180 seconds — slow site, streaming stalled, or a stop-button mismatch. The error details now name the cause (`no_response`, `text_never_stable`, or `generating_indicator_never_cleared`). | A stalled stream whose answer is already complete is accepted after `stall_grace_seconds` (default 40 s), so this row should be rare. If it recurs, point `completion_indicator` at the site's copy button, then run the selector doctor. A hung chat is abandoned (not retried into) and the lane continues in a fresh tab. |
| `empty_response` | The response container held no text. | The answer block matched but was empty (wrong container, or the site collapsed it). | Verify `response_container` with the selector doctor. |
| `browser_unavailable` | No system Edge or Chrome could be located — or the browser chosen in Settings → Browser failed to launch. | The automation drives your installed browser and never downloads one. With an explicit browser choice the message names the install or custom path. | Install Microsoft Edge or Chrome, pick a detected install, or fix the custom executable path. Use **Validate** in Settings → Browser (it launches the browser and reports the real version); check the job log's "AI automation browser:" line for what was actually used. Do not run `playwright install`. |

### Page readiness (why "still loading" is not "logged out")

Client-rendered chat sites (Duck.ai, ChatGPT) answer the browser long before
their composer exists. Every run, health check and doctor therefore waits up
to **20 seconds** (plus one reload) for the composer before judging the page:

- composer visible and enabled → `ready` (guest mode included);
- a visible login wall / challenge → the matching human-step code;
- nothing after the deadline → `selectors_stale` with a message that says
  "this is not a sign-in problem".

A human-step tab (sign-in, CAPTCHA, block) is deliberately left open so you
can act in it; the next run closes the previous one.

## Chapter-level codes (frozen)

These are stored on the chapter row and shown per chapter. This four-code vocabulary is frozen
(contract invariant): it covers the **summarizing** phase; scraping failures use the scraper
codes in the next section.

| Code | Meaning | What to do |
| --- | --- | --- |
| `EXTRACT_EMPTY` | Nothing usable came back: the response container was empty, or the extracted text failed validation for emptiness. | Retry the chapter; if it repeats, check the `response_container` selector with the doctor. |
| `EXTRACT_TIMEOUT` | No usable answer within the time limit: the response never completed (180 s timeout), or a required selector stopped matching mid-run. | Retry the chapter; if it repeats, run the selector doctor and check site slowness. |
| `VALIDATION_LENGTH` | The extracted text was outside the accepted length bounds (80-2000 characters) — the model answered too briefly or rambled. | Retry the chapter (the AI may answer differently); a different summary style preset can also change answer length. |
| `VALIDATION_ERROR_MARKER` | The answer contained an error/refusal marker, or simply echoed the prompt back instead of summarizing. | Retry the chapter. Persistent echo/refusals usually mean the prompt is hitting a content filter or the model is confused — try a different summary style preset or split the range smaller. |

## Scraping-side chapter codes

Chapters can also fail during the scraping phase, with these codes:

| Code | Meaning | What to do |
| --- | --- | --- |
| `HTTP_404` | The chapter or TOC URL is gone. | The novel may have moved or been deleted on the site. |
| `HTTP_403` | Forbidden without a Cloudflare signature. | Session/IP issue; the headed persistent browser may help on retry. |
| `CLOUDFLARE_BLOCK` | A Cloudflare or CAPTCHA challenge page was detected. | When a job hits a challenge during scraping, the job pauses (`PAUSED`) and leaves the challenge tab open in the visible Edge/Chrome window. Solve the challenge manually in that browser window, then click **Resume** in the Queue. |
| `TIMEOUT` | The request or page render timed out. | Retry; check connectivity (transient timeouts/5xx/429s automatically retry with exponential backoff). |
| `PARSE_ERROR` | Fetched, but no chapter content could be found (layout drift). | Retry once; persistent failures can be fixed by dropping a custom `.json`/`.yaml` adapter config into `%APPDATA%\NovelSummary\adapters\`. |
| `EMPTY_CONTENT` | Extracted text under 40 characters — often a locked or paywalled chapter. | Confirm the chapter is freely readable on the site. |
| `NETWORK` | Connection-level failure (DNS, refused, TLS). | Check connectivity, then retry. |
| `UNKNOWN` | Anything unclassifiable; the HTTP status is preserved in the error message. | Retry; report persistent occurrences to a contributor. |

### Chapter quality flags

Scraped chapters undergo automatic quality checks and may show a warning pill in the chapter table:

- `EMPTY`: extracted text is blank or under 40 characters.
- `TOO_SHORT`: extracted text has fewer than 80 words (e.g. a stub or short author announcement).
- `TEASER_LOCKED`: chapter looks like a paywalled/premium teaser or preview gate.
- `DUPLICATE`: chapter body matches another chapter of the same novel (e.g. site mis-link).

## "Retry failed chapters"

The **Retry failed chapters** button appears in the Novel Detail view (next to Create Job and in
the Failed Chapters panel) whenever the novel has a chapter whose scrape or summary failed. What
it does:

- It finds the latest job of that novel whose chapter range covers the failed chapters and asks
  the sidecar to retry it (`POST /api/jobs/{id}/retry-failed`, verified in
  `sidecar/routers/api.py` and `contracts/job-state-machine.md`).
- A retry is only legal on a `FAILED` job; on any other status the app shows the sidecar's
  conflict error verbatim (e.g. "cannot retry-failed job in status DONE").
- Retrying re-enters the scraping phase if any chapter in the job's range still needs scraping;
  otherwise it re-enters summarizing if the output mode needs summaries and any chapter in the
  range still needs one.
- Only the chapters that still need work are touched — already-scraped chapters are served from
  the local cache with zero network requests, already-summarized chapters are skipped.
- If nothing in the range needs work, the app reports "nothing to retry" and the job stays
  failed.
- If no existing job covers the failed chapters, the button creates a new job spanning exactly
  the failed range (SUMMARY mode) — processing that range retries the failed chapters.

## Quick diagnostics checklist

1. **Sidecar not connected?** The window shows "Sidecar connected: false" — see the README
   troubleshooting table first; nothing else works without the sidecar.
2. **One chapter or every chapter?** A single failed chapter is usually site noise — retry it.
   Every chapter failing is configuration: selectors, login, or quota.
3. **Is the AI site itself up?** Open it in a normal browser and send one chat manually.
4. **Selectors**: run Doctor v2 (live test) to get proposed replacement selectors right from the
   live DOM, then click **Accept all** or **Use** per key. The full manual loop is in
   `02-configuring-the-ai-site.md`.
5. **Quota/circuit**: check the AI usage & rate limits panel for chats created today and the
   circuit reason. The **Provider Health** panel shows the most recent error per provider.
6. **Multi-provider failover**: if only one provider is configured and it hits quota, enable
   failover in Settings and add backup providers from the preset list.
7. **PDF export failing** (WeasyPrint / `libgobject-2.0-0` error): the GTK3 runtime is missing —
   see the README prerequisites, and the packaging note in `../release/CHECKLIST.md`.
8. **Automation steps timeline**: open the log drawer for a job (Queue → View job logs) to see
   the last 20 automation steps with status, timing, and screenshot paths on failure.

### New run-level codes (Phase 2)

| Code | Meaning | What to do |
| --- | --- | --- |
| `network_error` | The browser received a network error mid-chat (ERR_NETWORK_CHANGED, etc.). | The batcher retries in a fresh chat tab automatically; if it recurs, check connectivity. |
| `rate_limited` | A "try again in X" banner was detected. | The batcher parses the cooldown time and waits automatically; no action needed unless the banner recurs repeatedly. |
| `browser_closed` | The user closed the AI browser window during a job. | The batcher attempts one reopen; if unavailable it pauses the job cleanly — resume to continue. |

### Rolling failure screenshots

Every chapter that fails automation now saves a screenshot to
`%APPDATA%\NovelSummary\logs\screenshots\`. The folder is capped at 50 files / 25 MiB (oldest
pruned first). Screenshots are referenced in the **Automation steps timeline** in the log drawer —
hover the step or read the `screenshot_path` field.

## Logs, Diagnostics & Crash Recovery

- **Copy diagnostics**: Click **Copy diagnostics** under **Settings → Diagnostics & logs** (or on the React crash fallback screen) to copy a redacted JSON bundle to your clipboard. This includes platform info, application versions, database schema version, uptime, sanitized settings (all tokens and passwords masked), and recent sidecar logs.
- **Sidecar logs**: NovelSummary writes structured JSON logs to stderr and to a rotating log file at `%APPDATA%\NovelSummary\logs\sidecar.log` (up to 5 rotated files, 2 MiB each), tagged with `job_id` and `chapter_index`. Click **Open logs folder** under **Settings → Diagnostics & logs** to view them.
- **Crash logs**: If the Rust desktop shell or Python sidecar terminates abnormally, dedicated crash files are appended:
  - Rust shell panics: `%APPDATA%\NovelSummary\logs\panic.log`
  - Python unhandled exceptions: `%APPDATA%\NovelSummary\logs\crash.log`
- **Application updates**: In **Settings → About & Updates**, click **Check for updates** to check whether a newer signed release is available from the GitHub Releases channel.
- **Automatic DB backups**: Before opening or migrating an existing `novel-summary.db` on startup, the sidecar writes a consistent SQLite backup under `%APPDATA%\NovelSummary\backups\` and keeps the **last 5** backups automatically. (Round 1: the backup runs right after the sidecar is reachable, no longer in front of it.)

### Slow first launch after installing or updating (Windows Defender)

The very first launch of a freshly installed build can take noticeably
longer than later ones: Windows Defender's real-time scanning walks the
whole sidecar bundle (every DLL and Python extension) on first touch. This
is a one-time cost per build — warm starts are unaffected. If the cold
start bothers you, you can add a Defender exclusion for the install folder
as a **manual user decision** (the app never changes Defender settings):

```powershell
Add-MpPreference -ExclusionPath "$env:LOCALAPPDATA\Programs\NovelSummary"
```

Startup timing details live in `docs/perf/BOOT.md`; the sidecar's per-stage
startup trace is available to diagnostics tooling via
`GET /api/system/boot-trace`.
