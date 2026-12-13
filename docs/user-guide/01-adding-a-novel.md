# Adding a novel

This page walks through registering a novel, reading the table-of-contents preview, and
queueing the first job. Navigation: **Library** (left sidebar) is the grid of novel cards.

## First-run onboarding wizard & sample novel

On a fresh installation, NovelSummary opens an onboarding wizard that guides you through:
1. **Prerequisites check:** Verifies that your Windows system has Microsoft Edge or Google Chrome installed for headed browser automation, and Microsoft WebView2 Runtime for the desktop shell.
2. **AI Provider Profile:** Lets you choose a default web AI provider (DuckDuckGo AI Chat, ChatGPT Web, Claude Web, or Custom).
3. **Doctor diagnostics:** Runs a quick probe to test connection health.
4. **Sample novel:** Lets you automatically install *"The Ledger of Drowned Ships"* (an 8-chapter sample novel with pre-generated chapter summaries) so you can explore the Reader, annotations, and export features immediately without waiting for a scraping run.

You can re-open this wizard anytime from the **Command Palette** (`Ctrl+Shift+P` → *First-Run Setup Wizard*) or from **Settings → General**.

## Add the novel via the Library

1. On the Library page, click **Add novel**.
2. In the "Add novel" dialog, paste the novel's URL into **Novel URL**. The URL must start with
   `http://` or `https://` — the form validates this before submitting.
3. **Title** and **Author** are optional. Leave them empty to use whatever the scraper finds on
   the site; fill them in to override the scraped values (useful when a site's title is messy or
   the author metadata is missing).
4. Click **Add novel**. The sidecar fetches the site's table of contents and registers the novel
   with one chapter row per TOC entry, all starting in "pending" state. No chapter text is
   downloaded at this point.

What can go wrong at this step:

- **"This novel is already registered"** (duplicate): each URL can be added once. Close the
  dialog and open the existing novel from the Library.
- **TOC fetch failure**: the sidecar could not load or parse the chapter list. Check the URL in
  a normal browser first. Sites behind hard bot walls may not be readable; the scraper's headed
  persistent browser profile handles many JavaScript-heavy or Cloudflare-fronted sites, but not
  every site.
- **Empty preview** ("No TOC entries were returned"): the novel is still registered. If the site
  loads its chapter list only after scrolling or clicking, the TOC parser may have found nothing;
  a job's scraping phase can still fetch chapters later if the site exposes them per chapter.

Supported sites: dedicated adapters exist for Royal Road, NovelBin, WebNovel, FreeWebNovel and
config-driven sites (e.g. ScribbleHub); every other site falls back to a generic parser that
handles paginated TOCs, AJAX TOCs, reversed chapter lists, split chapters, volume headings, and
readability/trafilatura extraction. You can also add support for a new site with zero code
changes by dropping a `.json` or `.yaml` adapter config into `%APPDATA%\NovelSummary\adapters\`
(see Settings → Startup for the exact path).

## Importing local EPUB and TXT novels

You can also import novels directly from local files without web scraping:

1. On the **Library** page, click **Import (EPUB/TXT)**.
2. Select either **EPUB E-Book (.epub)** or **Plain Text (.txt)**.
3. Choose your file:
   - **EPUB**: Automatically extracts book title, author, embedded cover art, and chapters from the e-book structure.
   - **TXT**: Automatically detects chapter headings (`Chapter 1`, `Chapter One`, `ACT I`, etc.) or splits large text into sensible chapter chunks.
4. (Optional) Provide title or author overrides.
5. Click **Import Novel**. The novel is registered in the database, with its parsed chapter text ready for reading or AI summarization.

## Checking for new chapters

- From the **Library** page, click **Check for updates** to re-fetch the table of contents for
  all registered novels. Novels with newly discovered chapters display a **"N new chapters"**
  badge on their card.
- From a **Novel** page, click **Check for updates** to check that novel specifically. New
  chapters are appended in `PENDING` state, and existing chapters whose title or URL changed are
  marked **Updated**. Click **Mark seen** to clear the badge.
- Enable **Check for new chapters at launch** in **Settings** to run an automatic check in the
  background each time the app starts.

## What the TOC preview shows

After the novel is registered, the dialog switches to a preview of the scraped table of
contents:

- The first **10 chapters** are listed with their chapter index, title (or "Chapter N" when the
  site has no title) and two status badges per row: scrape status and summary status.
- If the novel has more chapters, a "…and N more" line shows the remainder. The preview is
  truncated for readability; all chapters are registered in the database.
- Nothing is cached or downloaded yet — the preview is the chapter list only.

From the preview you can either **View novel** (opens the novel's chapter table) or
**Create job now** (opens the Create Job dialog pre-filled for this novel).

## Create a job: range and output mode

Open the novel from the Library and click **Create job** (or use "Create job now" straight from
the Add Novel preview). The dialog asks for a chapter range and an output mode.

### Range defaults

- **Start chapter** defaults to the *first pending chapter* — the earliest chapter that has not
  been summarized yet (falling back to the earliest not-yet-scraped chapter, then chapter 1).
  This means a second job continues where the previous one stopped.
- **End chapter** defaults to the *last chapter* of the novel.
- Both fields are plain dropdowns; the dialog refuses to submit when start is greater than end
  ("End chapter must be greater than or equal to the start chapter.") or when the range falls
  outside the novel ("Chapters must be between 1 and N.").

### Output modes

| Mode | What it does | What it produces |
| --- | --- | --- |
| `Summary` | Sends each in-range chapter to the AI chat site and stores the returned summary | Per-chapter summaries in the database, readable in the Summary Reader and exportable |
| `Original` | Skips the AI entirely — no chats are opened | Cleaned original chapter text only (already scraped), exportable without any AI involvement |
| `Both` | Summarizes like `Summary` and keeps the cleaned original text as well | Both texts per chapter; exports can later pick either content mode |

`Original` is useful to build an offline reading copy of a novel without spending any of the
AI site's daily quota.

### Summary style

The dialog also shows a **Summary style** dropdown. The summarizer engine itself ships four
presets — `detailed_prose` (the default), `bullet_points`, `character_focused` and
`cliffhanger_aware` — selected through the `summarizer.prompt_template` setting (see
`02-configuring-the-ai-site.md`). The dropdown's current choice is stored as a local preference
in the app's storage (`ns.summaryStyle`) until per-job style wiring is complete; it is not part
of the job request itself, which sends only the novel, the range and the output mode.

## After you click "Create job"

The job is created in `QUEUED` state and appears in the **Queue** view. A job moves through the
phases scraping → summarizing → exporting (see `contracts/job-state-machine.md`); the Queue
shows the current phase, a progress bar and a per-job log drawer. Chapters that already have
usable scraped text are never fetched again, so re-running or extending a range is cheap.

If chapters fail during the run (site hiccups, quota, stale selectors), they are listed with an
error code and can be retried — see `04-troubleshooting.md`.

## Where the data goes

- Chapter text and summaries: the SQLite database at
  `%APPDATA%\NovelSummary\novel-summary.db`.
- A copy of each chapter's raw HTML is kept at
  `%APPDATA%\NovelSummary\raw\{novel_id}\{chapter_index}.html` as a cache.
