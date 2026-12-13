# First real run

This page is the end-to-end walkthrough with a real novel and a real AI chat
site: build and start the app, configure the AI provider, run the selector
doctor, summarize the first 10 chapters, and export the result as EPUB. Every
step lists the literal command or click path and what you should see.

**Human-only steps are marked 🧑 HUMAN.** They need your AI-site account, a
CAPTCHA solve, or a novel only you can pick — nothing in the app can do them
for you, and no test can fake them.

Steps 1 and 2 are one-time setup; the machine steps take about 10 minutes plus
whatever your AI site needs per chapter. Full prerequisite install commands
(Rust + MSVC, Node 20+, Python 3.12+, pnpm, Edge or Chrome, GTK3 for PDF) live
in the README — those installs are 🧑 HUMAN too (Windows shows UAC prompts).

## 1. Install workspace dependencies (once per checkout)

```powershell
pnpm install
```

Expected (exit 0; on a fresh checkout the middle lines list the install):

```
Scope: all 2 workspace projects
Lockfile is up to date, resolution step is skipped
Already up to date
Done in 2.9s using pnpm v12.21.0
```

If `pnpm: command not found`, see the README troubleshooting table.

## 2. Build the frozen sidecar

```powershell
pnpm build:sidecar
```

This creates a dedicated build venv at `sidecar\.venv-build`, runs PyInstaller,
and copies the result where the Tauri shell expects it. Expected (2–5 minutes):

```
Sidecar binary ready: C:\...\novel-summary-p4-c\src-tauri\binaries\novel-summary-sidecar-x86_64-pc-windows-msvc.exe
```

and exit code 0. The exe is roughly 80 MB (PyInstaller onefile). Rebuild after
any sidecar code change; the binary is git-ignored, so every fresh checkout
needs this step.

## 3. Start the app

```powershell
pnpm tauri dev
```

What you should see, in order:

1. Vite dev server line, with `➜  Local:   http://localhost:5173/`:

   ```
   VITE v6.4.6  ready in 406 ms
   ```

2. The first run also compiles the Rust shell — expect several minutes of
   `Compiling …` lines before the window appears (with a warm build cache the
   compile finishes in seconds: `Finished `dev` profile … in 12 s`). The
   window opens after `Running `target\debug\novel-summary.exe``.
3. A desktop window titled **NovelSummary** (1280×800).
4. 1–2 seconds after the window opens, the sidebar footer badge flips to
   **Sidecar connected: true** (it correctly shows `false` during the first
   seconds while the sidecar exe unpacks and boots). If it stays `false`,
   keep the window open and check the README troubleshooting table — nothing
   else works without the sidecar.

If step 1 aborts with `Error: Port 5173 is already in use`, another
NovelSummary dev instance (or any vite dev server) is still running — close
that window first, then run the command again.

## 4. Configure the AI provider  🧑 HUMAN

This step is human-only because it is **your** chat site and **your** account:
the app never hardcodes providers and never touches paid APIs.

1. Open **Settings** in the left sidebar. In **Summarizer provider** fill:
   - **Name** — any label, e.g. `my-free-chat`.
   - **Provider URL** — the full chat page URL of your AI site.
   - **Selectors (JSON)** — start from the defaults and change only keys that
     your site's markup needs; see `02-configuring-the-ai-site.md` for the
     six keys and their meaning.
   - **Timing** — the defaults (20 s between sends, 8 chats before a 180 s
     cooldown, 40 chats/day) are deliberately polite; keep them for the first
     run.
2. Click **Validate**. Expected: the line
   `Provider settings are valid — saved.` A red `Invalid JSON: …` or the
   server's verbatim 422 detail means fix and re-validate.
3. Click **Save settings**. Expected toast: **Settings saved**.
4. 🧑 **Sign in once**: click **Run selector doctor** — a visible browser
   window opens your chat page (10–30 s). Sign in manually there if the site
   asks. The session persists in the dedicated profile at
   `%APPDATA%\NovelSummary\ai-profile\`, so this is normally a one-time step.

## 5. Run the selector doctor until it says ready

In **Settings → Summarizer provider**, click **Run selector doctor** again
after signing in. Expected: a report block with one dot per check and an
overall status line starting `Selector doctor — ready` (full-page screenshot
and HTML artifacts land under
`%APPDATA%\NovelSummary\artifacts\doctor-{timestamp}\`).

Verdicts that still block the job, and their fix:

| Verdict | Meaning | Fix |
| --- | --- | --- |
| `login_required` | A login wall / challenge is actually visible (a still-loading page is never reported this way) | 🧑 Sign in in the browser window the doctor left open, run the doctor again |
| `selectors_stale` | `input` or `response_container` matched nothing, **or** the page never finished loading within ~20 s | Follow `06-updating-selectors.md`; if the screenshot is a loading skeleton, check the URL/network first |
| `unreachable` | The URL did not answer | Check the URL in a normal browser first |

The doctor reports; it never solves CAPTCHAs or clicks anything. When it
prints `ready`, continue.

## 6. Add the novel  🧑 HUMAN (you pick which one)

1. **Library → Add novel**, paste the novel's TOC URL (Royal Road, NovelBin
   and WebNovel have dedicated adapters; other sites use the generic parser).
   Title/Author may stay empty.
2. Click **Add novel**. Expected: the dialog switches to a TOC preview — the
   first 10 chapters listed with scrape/summary badges, plus an
   `…and N more` line when the novel is longer.

## 7. Create the first 10-chapter job

On the novel's page (or straight from the preview, via **Create job now**):

1. **Start chapter** `1`, **End chapter** `10` — for a fresh novel the start
   defaults to the first pending chapter, so `1` is already selected.
2. Output mode **Summary** (the mode that exercises the AI automation).
3. Summary style `detailed_prose` is fine for a first run.
4. Click **Create job**. Expected: toast **Job created** and the app switches
   to the **Queue** page with the job in `QUEUED` state.

## 8. Watch the run

The job moves through phases scraping → summarizing → exporting
(`contracts/job-state-machine.md`). Click **View job logs** on the row to
follow per-chapter lines as they happen.

What to expect:

- Scraping 10 chapters takes seconds to a few minutes (site-dependent).
- Summarizing is paced by the anti-abuse guard: at the default 20 s minimum
  interval plus jitter, 10 chapters take **roughly 4–10 minutes**. A new
  browser chat is opened per chapter.
- 🧑 **HUMAN interruptions are normal**: if the job pauses with
  `login_required` or a CAPTCHA appears in the automation window, do the
  manual step it names, then click **Resume job** on the queue row.
- Chapters that fail individually (timeout, empty answer) are listed in the
  Failed Chapters panel with their error code — retry them after the job
  finishes (`04-troubleshooting.md`).

Expected end state: the row shows **DONE** with a progress bar at 100 %, and
the novel page shows `10 / 10 summarized`.

The pipeline (create job → phases → DONE → EPUB artifact on disk → clean
shutdown) is exercised end-to-end by the automated test suite
(`pnpm verify:all`, see `CONTRIBUTING.md`) — the same runner the app uses.

(A SUMMARY-mode run additionally spends your AI site's quota — that is the
🧑 HUMAN part automated tests cannot cover.)

## 9. Export the EPUB

1. In **Queue**, click **Export** on the finished job.
2. In the dialog keep Format **EPUB** and Content mode **Summary**, then
   submit. Expected: toast `Export ready — <file path>`, an inline result line
   repeating the path, and the file in `%APPDATA%\NovelSummary\exports\`.
3. The export history under the job row offers **Download** and, for EPUB,
   **Read** (an in-app EPUB viewer).
4. To read chapter summaries without exporting: open the novel in the Library
   and click **Continue** — the Summary Reader opens at your last-read chapter
   (`←`/`→` flip chapters, `Esc` closes).

## 10. Quit

Press `Ctrl+Q` in the app window (or close the window). The dev terminal
exits and the sidecar process is killed by the shell.

## Where your data lives

| What | Path |
| --- | --- |
| SQLite database | `%APPDATA%\NovelSummary\novel-summary.db` |
| Exported EPUB/PDF/TXT | `%APPDATA%\NovelSummary\exports\` |
| Raw scraped chapter cache | `%APPDATA%\NovelSummary\raw\{novel_id}\{chapter_index}.html` |
| Selector doctor artifacts | `%APPDATA%\NovelSummary\artifacts\doctor-{timestamp}\` |
| AI-site browser profile (your sign-in) | `%APPDATA%\NovelSummary\ai-profile\` |

Next steps: change the summary style preset (`02-configuring-the-ai-site.md`),
export other formats, or queue the next range — start chapter defaults to the
first pending chapter, so a fresh job just continues.
