# NovelSummary

NovelSummary is a Windows 10 desktop app that turns long-running webnovels into
per-chapter summaries. It scrapes chapter pages from the novel's site (or imports local EPUB and
TXT files), batches them to free AI Web UI providers driven by browser automation (no API keys, no
paid services), stores the extracted summaries in a local SQLite database, and exports the result as
EPUB, PDF or TXT. The desktop shell is Tauri 2 (Rust + the system WebView2); all scraping,
summarizing and exporting happens inside a Python sidecar process that talks HTTP over `127.0.0.1`
with a per-launch bearer token.

The app ships everything below. The built-in reader is a full reading application, not a
preview pane.

## Features

### App features

**Library**
- Responsive novel grid and compact list view toggle with cover art, author, summary progress and status badges (new, in progress, done, failed, job active), plus per-novel export counts.
- Shelves / Collections and status tabs (Reading, On Hold, Completed) with interactive `#tag` chips.
- Continue reading top row for one-click resumption at the exact chapter.
- Custom drag-and-drop / arrow reordering and sorting (recently read, title A-Z, progress, custom).
- Local EPUB and TXT novel import with automatic chapter and metadata parsing.
- Add a novel by URL with optional title and author overrides; the table of contents is
  fetched and previewed before any chapter is downloaded. Duplicate URLs are rejected, and
  the preview can open the novel or start a job immediately.
- Dedicated adapters for several webnovel sites, with a generic parser fallback for others.

**Novel page**
- Cover, title, author, source site, progress and status, plus novel health, stats, scratchpad notes,
  check-for-updates, and state export.
- Edit the title, author and cover image; delete the novel together with its chapters, jobs,
  logs, export history, glossary and stored reading progress.
- Failed-chapter panel with one-click retry, plus configurable "Scrape / Summarize next N" quick
  actions.
- Full-width chapter table with mini-map, range selection, sortable index, title, scrape, summary
  and unified read-state columns; text search; tri-state filters (pending summary, unread summary,
  read summary, scrape complete); status badges; error details on hover; and Read / Re-read actions
  with read markers.
- Multi-select chapters with bulk action bar: rescrape, resummarize, delete, and mark read/unread.
- Create-job dialog with start and end chapter pickers, a chapter finder, Summary / Original /
  Both output modes, summary style presets and a custom prompt.

**Search**
- SQLite FTS5 global search (Ctrl+K) over chapter titles, summaries, original text, notes and highlights with BM25 ranking, auto-selected snippets with `<mark>` tags, and filters (novel, chapter range, summary-only).

**Backup & Restore**
- One-click export of the entire library (database, settings, and covers) as a version-stamped zip archive.
- Byte-identical round-trip restoration using SQLite's live Online Backup API.
- Rolling automatic weekly backups with 4-week snapshot retention.

**Queue**
- Job Engine v2 with immutable config snapshots, scheduler, strict state transitions, and per-chapter
  attempt tracking.
- Pre-flight checks, job lanes, and attention flow for jobs grouped by state with live refresh,
  progress bars and status badges.
- Pause, resume, cancel, retry failed chapters and export a job's output.
- Per-job log drawer with auto-scroll and jump-to-latest.
- Export history per job: download the file, reveal it in Explorer, or open an EPUB in the
  built-in EPUB reader.

**Export**
- EPUB, PDF and TXT output built from stored summaries or cleaned original text.
- Custom export folder, with open-folder and use-default actions.
- Per-format document editor: reorder or include/exclude cover, contents and chapters; chapter
  numbering; drop caps; heading template; body font, size and paragraph style; EPUB nav page;
  PDF page size, margins, page numbers and running header; TXT title header and chapter
  separator.

**Settings**
- AI Web UI provider preset manager: apply built-in or saved presets, save the current setup as a
  preset, delete presets, and see when a preset still needs verification.
- Editable CSS selectors with server-side validation.
- Fast connection check and a slow selector doctor that opens the AI site, probes every
  selector alternative, and saves screenshot and HTML artifacts.
- Timing controls (minimum interval, cooldown calls and seconds, stability polls) and RAM-bounded
  parallel summarization tab count with browser cache capping and bloat pruning.
- Summary validator master and per-rule toggles.
- AI usage and rate-limit panel showing the current interval, cooldown progress, circuit
  state, consecutive failures and last error, with a circuit reset.
- Startup and reader defaults: open the last book on launch and dock the reader beside the
  library.
- Export defaults, export location and per-format document composition.
- Appearance theme, desktop notifications, global keyboard-shortcut cheatsheet and About.

**App shell**
- Sidebar navigation, light/dark theme toggle and page-zoom controls.
- App-wide page zoom from the sidebar, Ctrl +/-, Ctrl 0 and Ctrl + wheel, persisted between
  launches.
- Sidecar connection gate, toast notifications, and global shortcuts (Ctrl+K for Search,
  Ctrl+Q to quit).
- Desktop notifications when a job finishes, fails or pauses.

### Reader features

**Opening and layout**
- Optional launch restore: the app opens the last book at the last reading position, full
  window, and can be set to start on the Library instead.
- Immersive full-window reading or a resizable docked panel, switchable from the toolbar.
- OS fullscreen, close back to the library, and a distraction-free surface.
- Summary, Original and Split views with synchronized chapter navigation, a draggable split
  divider (double-click resets it) and independent position memory per pane and chapter.
- Continuous scrolling or paginated reading with page controls.
- Toolbar at the top, bottom or hidden; move to the top edge to reveal a hidden toolbar.

**Typography and themes**
- Light, dark, sepia and custom paper colors (background, text and accent).
- Four font families, text size 14–30 px, line spacing, column width, fit-the-full-pane width
  and pane margins; all persisted.
- Five highlight colors.

**Reading aids**
- Percent read and estimated time left from a configurable words-per-minute setting.
- Auto-scroll with a live speed slider; any wheel or pointer input stops it.
- A next-chapter action at the end of a chapter.

**Read aloud**
- Bundled offline Kokoro and Piper neural TTS engines with a voice pack install UI, plus automatic
  fallback to system voices.
- Voice picker, 0.5–3× playback speed, sentence-level highlighting and a now-reading bar.
- Play, pause, stop, previous/next sentence, and Left/Right arrows while reading aloud.
- Sleep timer (5, 15, 30 or 60 minutes) and automatic chapter advance.
- Listen from here for any selected passage.

**Progress and navigation**
- Exact per-novel, per-chapter and per-pane position stored in the database and restored when
  the reader reopens.
- Hover the left edge for the table of contents: chapter list with scrape/summary badges,
  current-chapter highlight, automatic scroll to the current row, pinning, and a toolbar
  button for touch input.
- Quick chapter search by number or title.
- Previous/next chapter buttons and configurable keyboard shortcuts with reset-to-defaults.
- Keyboard scrolling: arrows, Page Up/Down, Space/Shift+Space, Home/End, and left/right page
  flips in paginated mode.

**Annotations**
- Select text to highlight it in five colors, add a note, listen from that point, define a
  word or copy the passage.
- Bookmarks at the current position.
- Collection drawer for the whole novel with filters for bookmarks, highlights and notes;
  jump to a passage, recolor a highlight, and edit or delete a note.

**Reader extras**
- Pinch/optical zoom over the active pane (trackpad pinch, touch pinch, Ctrl + wheel or
  Alt + wheel) with a scale chip to reset; zoom resets on chapter or mode change.
- Dictionary lookup for selected words with a local cache and an offline message.
- Rich rendering of preserved summary formatting — headings, bold/italic, lists, quotes, code
  blocks, tables and links — with a plain-text fallback.
- Re-summarize the current chapter from the toolbar with live job status; a failed refresh
  keeps the previous summary.

Built by **@lowkeygud**.

## Windows 10 prerequisites

Install these once, then reopen the terminal so PATH changes take effect.

- **Rust (stable, MSVC toolchain)** — the MSVC toolchain needs Visual Studio Build Tools with
  the "Desktop development with C++" workload:

  ```powershell
  winget install --id Microsoft.VisualStudio.2022.BuildTools -e --override "--quiet --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
  winget install --id Rustlang.Rustup -e
  rustup default stable
  ```

- **Node.js 20+**:

  ```powershell
  winget install OpenJS.NodeJS.LTS
  ```

- **Python 3.12+**:

  ```powershell
  winget install Python.Python.3.12
  ```

- **pnpm**:

  ```powershell
  corepack enable pnpm
  ```

  (or `npm install -g pnpm`)

- **A system browser** — Microsoft Edge or Chrome. The automation drives your installed browser;
  nothing is downloaded (`playwright install` is never used in this project). PDF export also uses
  the system browser via Playwright `page.pdf()` (no GTK3 or external PDF runtimes required).

## First run

From the repo root:

1. Install workspace dependencies (frontend + the Tauri CLI, which comes from `devDependencies`
   in the root `package.json` — no global install needed):

   ```powershell
   pnpm install
   ```

2. Build the Python sidecar into `src-tauri\binaries\` (this creates a dedicated build venv at
   `sidecar\.venv-build` and never touches your global Python; `pnpm build:sidecar` is a shortcut
   for the same script):

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build-sidecar.ps1
   ```

3. Start the app in dev mode (this automatically starts the vite dev server for the frontend and
   then opens the desktop window):

   ```powershell
   pnpm tauri dev
   ```

After the window opens, wait 1-2 seconds for the sidecar handshake and health check. The app
shows **"Sidecar connected: true"** when the shell reached the Python sidecar. If it shows
**"Sidecar connected: false"**, the window still opens but views show connection errors until
the sidecar is reachable — see Troubleshooting.

## First novel walkthrough

A fuller version of each step lives in `docs/user-guide/`.

1. **Add the novel** — Library view, "Add novel" button, paste the novel's URL (title and author
   are optional overrides). The app fetches the table of contents and previews the first 10
   chapters. See `docs/user-guide/01-adding-a-novel.md`.
2. **Check the TOC preview** — chapter indices, titles and scrape/summary badges. Nothing is
   downloaded yet; only the chapter list is registered.
3. **Select a range and create a job** — on the novel page, "Create job" opens a dialog where
   start defaults to the first pending chapter and end to the last; pick SUMMARY, ORIGINAL or
   BOTH output. See `docs/user-guide/01-adding-a-novel.md`.
4. **Configure the AI site once, before the first summarizing job** — Settings, "Summarizer
   provider" section: enter the chat site's URL and the CSS selectors for its input box, send
   button and response container. See `docs/user-guide/02-configuring-the-ai-site.md`.
5. **Run the selector doctor** — the doctor opens the AI site in a visible browser window,
   probes every selector alternative and saves a screenshot plus the page HTML to an artifacts
   folder you can open to fix selectors. Takes roughly 10-30 seconds.
6. **Watch the Queue** — the Queue view shows each job's phase (scraping, summarizing, exporting)
   with a log drawer per job. Failures appear per chapter and can be retried with
   "Retry failed chapters". See `docs/user-guide/04-troubleshooting.md`.

## Where files live

Everything the app writes lives under one data directory (override with the
`NOVEL_SUMMARY_DATA_DIR` environment variable; default paths verified in `sidecar/main.py`,
`sidecar/scraper/paths.py`, `sidecar/exporter/__init__.py` and
`sidecar/summarizer/selector_doctor.py`):

| What | Path |
| --- | --- |
| SQLite database | `%APPDATA%\NovelSummary\novel-summary.db` |
| Exported EPUB / PDF / TXT | `%APPDATA%\NovelSummary\exports\` |
| Raw scraped HTML cache | `%APPDATA%\NovelSummary\raw\{novel_id}\{chapter_index}.html` |
| Selector doctor artifacts | `%APPDATA%\NovelSummary\artifacts\doctor-{timestamp}\` |
| Scraper browser profile | `%APPDATA%\NovelSummary\scraper-profile\` |
| AI-site browser profile | `%APPDATA%\NovelSummary\ai-profile\` |

The raw HTML cache makes re-scraping free: a chapter that was already scraped with non-empty
text is never fetched again.

## Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Window shows "Sidecar connected: false", or the dev terminal logs "sidecar stdout closed before the handshake arrived" / health-check timeout | The sidecar exe is missing, crashed at startup, or something printed to stdout besides the single `NOVEL_SUMMARY_HANDSHAKE {...}` line; a stale `novel-summary.db-wal` can also block startup | Run `pnpm build:sidecar` again and restart; check the `[sidecar]` stderr lines in the dev terminal; delete `%APPDATA%\NovelSummary\novel-summary.db-wal` if a stale WAL lock is mentioned |
| Job fails with `browser_unavailable` | No system Edge or Chrome could be located (the automation never downloads a browser) | Install Microsoft Edge or Chrome; do not run `playwright install` |
| Job pauses with `login_required` | The AI chat site shows its logged-out state | Open the site in the app's browser window, sign in manually, then resume the job |
| Chapters fail with `selectors_stale` | The AI site changed its layout and a required selector (input box or response container) no longer matches | Run the selector doctor, open the saved screenshot/HTML artifacts, update the selectors JSON in Settings, run the doctor again until it reports ready |
| Job pauses with `quota_exceeded` or `circuit_open` | Daily chat quota used up, or the circuit breaker tripped (3 consecutive chapter failures, or one CAPTCHA/block) | Resume the next day, or raise `daily_quota` in Settings; for the circuit, fix the underlying cause first, then resume |
| Window does not render / error mentioning WebView2 | WebView2 Runtime missing (common on fresh Windows 10) | `winget install Microsoft.EdgeWebView2Runtime` and relaunch |
| Rust build errors like "link.exe not found" | MSVC toolchain missing — rustup installed without the VS Build Tools C++ workload | Install VS Build Tools with the C++ workload (command in Prerequisites above), then `rustup default stable` |
| `pnpm: command not found` / not recognized | pnpm not installed or corepack shim not enabled | `corepack enable pnpm` (admin PowerShell) or `npm install -g pnpm`; reopen the terminal |

More error codes and their exact wording: `docs/user-guide/04-troubleshooting.md`.

## How to build a release

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build-sidecar.ps1
pnpm tauri build
```

`pnpm tauri build` first builds the frontend (`beforeBuildCommand` in
`src-tauri/tauri.conf.json`), then compiles the Rust shell and bundles the Windows installer.
The bundle target configured in this repo is **NSIS only** (`bundle.targets: ["nsis"]` — no MSI),
so the output is an NSIS `.exe` installer under `src-tauri\target\release\bundle\`. The release
day checklist with per-item verification steps lives in `docs/release/CHECKLIST.md`.

## Architecture (for contributors)

```
+--------------------------------------------------------------------------+
|  NovelSummary.exe  (Tauri 2 shell — Rust, src-tauri/)                    |
|                                                                          |
|  +---------------------+   eval: window.__NOVEL_SUMMARY__ = {port,token} |
|  | Rust shell          | ------------------------------------+            |
|  | (src-tauri/src/)    |   Tauri event "sidecar-status"      v            |
|  |  spawn_sidecar()    |                            +-----------------+   |
|  |  poll_health()      |                            | WebView2        |   |
|  |  kill on exit       |                            | React frontend  |   |
|  +----------+----------+                            | (frontend/)     |   |
|             |                                       +--------+--------+   |
+-------------|------------------------------------------------|-----------+
              |  spawn sidecar (Tauri externalBin)             |
              |  stdout: NOVEL_SUMMARY_HANDSHAKE {"port":N,    |
              |          "token":"...","pid":N}                |
              |                                    REST /api/* over
              v                                    http://127.0.0.1:<port>
+--------------------------------------------------------------------------+
|  novel-summary-sidecar.exe  (Python, PyInstaller --onefile)              |
|  FastAPI + uvicorn bound to 127.0.0.1 on an ephemeral port;              |
|  every route except GET /api/health requires Authorization: Bearer <tok> |
|                                                                          |
|  db/        -> SQLite: %APPDATA%\NovelSummary\novel-summary.db           |
|  scraper/   -> Playwright (HEADED browser): webnovel site + AI chat site |
|  exporter/  -> EPUB / PDF / TXT files                                    |
+--------------------------------------------------------------------------+
```

Startup handshake: the shell spawns the sidecar, which binds an ephemeral port, prints the single
`NOVEL_SUMMARY_HANDSHAKE {...}` line on stdout, and starts uvicorn. The shell parses it, polls
`GET /api/health` (10 s timeout), injects `{port, token}` into the WebView, and emits
`sidecar-status` events the UI listens to. If the sidecar binary is missing or unhealthy, the
shell logs the reason, emits `{connected: false, reason: "..."}` and keeps running.

Contributor notes:

- **The AI-automation browser is VISIBLE (headed), not headless.** Headless browsers trigger bot
  checks on the AI chat site; a real, headed window is part of the automation strategy. Do not
  "optimize" it to headless.
- **Missing sidecar is not fatal.** If `src-tauri\binaries\novel-summary-sidecar-*.exe` is
  absent (or the handshake/health check fails), the window still opens showing
  **"Sidecar connected: false"**; views surface connection errors instead of data.
- **App data lives in `%APPDATA%\NovelSummary`** (override with `NOVEL_SUMMARY_DATA_DIR`).
- **`contracts/` is FROZEN.** Phase agents read `contracts/entities.ts`, `contracts/entities.py`,
  `contracts/schema.sql` and `contracts/summarizer-config.json`; never modify them (additive
  changes only, per the rules in `contracts/entities.ts`).
- The sidecar's stdout is reserved for the handshake line — never print anything else to stdout
  in sidecar code; logs go to stderr (uvicorn already does).
- The AI site is never hardcoded: the summarizer reads selectors, timing and the summary style
  preset from the `summarizer.provider` / `summarizer.prompt_template` settings rows.
- **Tauri MCP bridge is development-only**: an optional `tauri-plugin-mcp-bridge` crate
  (behind the `mcp` cargo feature) lets a coding agent drive the running app during
  development; it is never compiled into release builds. `withGlobalTauri` is `false`
  (see `src-tauri/tauri.conf.json`), so web content cannot reach `window.__TAURI__`.
