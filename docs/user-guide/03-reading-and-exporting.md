# Reading and exporting

This page covers the built-in Reader and the EPUB / PDF / TXT export pipeline.

## The Reader

Open any chapter that has a summary: on the novel's page, the chapter table shows a **Read** /
**Re-read** action on every row with a summary badge (the Library card's **Continue** reopens
the last-read position). The reader opens as a resizable docked panel; the ⛶ button (or the
`F` key) turns it fullscreen and distraction-free, and `Esc` / ✕ closes it.

The reader is built around `frontend/src/reader/` (shell: `ReaderView.tsx`, panes:
`ReaderPane.tsx`). Everything below was verified against the running app.

### View modes — Summary, Original, Split

* **Summary** — the AI chapter summary (rich formatting preserved, see below).
* **Original** — the scraped chapter text as it was published.
* **Split** — both panes side by side with an adjustable divider (drag it; double-click
  resets). Chapter navigation is synchronized: both panes always show the same chapter, and
  each pane keeps its own reading position per chapter.
* **Synchronized scroll** — in split mode, scrolling the summary or original smoothly scrolls
  the companion pane by proportional paragraph mapping.
* **Swap panes** — `W` or the ⇄ button swaps the left and right panes.

### Reading experience & typography (Reader v2)

* **Scroll or pages** — continuous scrolling by default; the Layout settings (or `P`) switch
  to paginated mode with page-flip controls.
* **Stable position restore** — reading positions anchor to the paragraph and character offset,
  not raw scroll pixels. Changing fonts, text size, line height, or themes never loses your place.
* **Bundled open fonts (offline)** — Literata (commissioned by Google for long-form reading),
  Atkinson Hyperlegible (developed by Braille Institute for maximum clarity), Classic Serif,
  Clean Sans, Dyslexic/Readable, and Mono. All fonts are bundled locally with zero network requests.
* **Typography controls** — text size (14–30 px), line height (1.2–2.4), paragraph spacing
  (0.4–2.5 em), column width / fit pane, pane margins (8–64 px), text justification (left vs
  justify), and auto-hyphenation.
* **Bionic reading** — bolds artificial fixation points at the beginning of words to guide eye
  saccades and improve reading flow.
* **Focus-line mode** — dims non-active paragraphs so only the current reading passage stands out.
* **Per-novel overrides** — customize fonts, size, and spacing for a specific novel without affecting
  others.
* **Live preview** — see typography and theme changes instantly in a sample box in the settings panel.
* **Theme editor with WCAG AA check** — Light, Dark, Sepia, and Custom themes. The custom theme
  editor includes a live WCAG AA contrast ratio badge (warning when ratio < 4.5:1).
* **Toolbar & Zen mode** — top, bottom, or hidden. Auto-hide chrome fades out the toolbar after
  3 seconds of inactivity and restores on mouse movement or click.
* **E-reader tap zones** — tap left 20% to turn back/scroll up, right 20% to turn forward/scroll down,
  center 60% to toggle toolbar.
* **Performance** — virtualized table of contents drawer (`@tanstack/react-virtual`) keeps 60fps
  smooth scrolling even on 5,000-chapter novels.

### Read aloud (text to speech upgrade)

Built on the operating system's speech engine — no cloud services, nothing extra installed.

* `T` or the ▶ button starts reading the active pane; the toolbar button and the floating
  bar pause / resume, and ⏹ stops.
* **Windows Natural voice preference** — detects and prioritizes installed Microsoft Natural / Neural
  voices in WebView2 over standard robotic voices.
* **Voice, speed & pitch** — pick any system voice, 0.5–3× playback rate, and 0.5–1.5 pitch.
* **Queue + prefetch** — smooth, gapless sentence transitions.
* **Sentence-level highlighting** — the sentence being read is marked in the text and kept
  in view.
* **Windows media keys** — `navigator.mediaSession` integration lets you use keyboard media keys
  (Play / Pause / Next Track / Previous Track) with novel and chapter metadata.
* **Automatic chapter transitions** — when enabled, finishing a chapter continues into the
  next one.
* **Sleep timer** — 5 / 15 / 30 / 60 minutes, then playback stops.
* **Listen from here** — select any passage and choose ▶ Listen from here.

### Reading stats & goals

* `G` or the 📊 button opens the Reading Stats & Goals dialog.
* **Active reading time** — tracks time spent actively reading or listening today and all-time.
* **Daily goals** — set daily reading goals (15m, 30m, 45m, 60m) with live progress bar.
* **Streaks** — tracks consecutive-day reading streaks and best all-time streak.
* **Local SVG chart** — visual bar chart showing minutes read and chapters completed over the
  last 7, 14, or 30 days.

### Highlights, notes, bookmarks & Markdown export

* **Select text** to get the selection menu: five highlight colors, ✎ Note, ▶ Listen from
  here, ◍ Define, and Copy.
* **Markdown notes & tags** — notes support Markdown formatting (`**bold**`, `*italic*`, lists,
  quotes) and `#tags` (e.g. `#character`, `#quote`, `#clue`).
* **Tag filtering** — filter saved annotations in the drawer by clicking tag chips.
* **Fast jump** — clicking an item in the drawer jumps directly to the chapter and paragraph,
  flashing a pulse animation on the passage.
* **Export to Markdown** — one-click "Export .md" downloads a complete, beautifully structured
  Markdown file of all highlights, tags, and notes for the novel, or "Copy MD" copies to clipboard.
* **Bookmarks** — `B` or the 🔖 button saves the current position.

### Productivity & shortcuts

* **Configurable shortcuts with conflict detection** — settings' Shortcuts tab: click an action,
  press any key combination. If a key is already assigned, real-time conflict detection warns you
  and offers to swap or overwrite.
* **Quick chapter search** — `C` opens the chapter picker: filter by number or title, Enter jumps.
* **Dictionary** — select a word and choose ◍ Define: definitions come from the free
  Free Dictionary API (no key, no account) with a local cache; offline it just says so.
* **Copy** — the selection menu copies any passage; chapters without a summary show a
  friendly empty state instead of blank space.

Summaries are stored verbatim as the AI site returned them (only line endings and outer
whitespace are normalized) — what you read is what the model wrote.

### Rich formatting is preserved

Chapters summarized with the current version also store the AI response's **rendered
formatting** — headings, bold/italic, bullet and numbered lists, quotes, code blocks, tables.
The built-in reader renders that rich text exactly like the chat did, and the **EPUB and PDF
exports embed the same structure**, styled to match (see the `.rich-body` rules in the shared
chapter stylesheet). Chapters summarized by older versions (or chapters where the formatting
capture failed) fall back to plain paragraphs automatically. TXT exports are plain text by
nature and always use the plain form.

For security, the captured HTML is whitelisted before anything stores, exports or renders it:
only content tags survive (no scripts, styles, event handlers or media), and links keep just a
safe `href`.

## Export defaults in Settings

**Settings → Export defaults** holds the defaults that pre-fill every export dialog:

| Setting | Stored as | Values |
| --- | --- | --- |
| Format | `export.default_format` | `EPUB`, `PDF`, `TXT`, `MARKDOWN`, or `HTML` |
| Content mode | `export.default_content_mode` | `SUMMARY`, `ORIGINAL` (Original text), or `BOTH` (Summary + Original) |

## Creating an export from the Queue

1. Go to **Queue** and find the job whose output you want.
2. Click the **Export** action on the job row (available on every job).
3. The **Export v2 Dialog** opens with:
   - **Format**: EPUB (eBook), PDF (Document), Plain text (.txt), Markdown (.md), or HTML (Single file).
   - **Content mode**: Summary, Original text, or Both (Summary + Original side-by-side / sequential).
   - **Chapter range**: fine-tune the exact `start_chapter` and `end_chapter` range.
   - **Annotations**: toggles to include your reader highlights and notes.
   - **Layout**: toggle "One chapter per page (page break)" and choose document templates.
4. Click **Preview** to generate a formatted HTML sample of the export before building the full file.
5. Click **Export**:
   - The export runs as a non-blocking background task with real-time percentage and chapter progress.
   - You can click **Cancel export** at any time.
6. When ready, the dialog provides:
   - **Open folder** — reveals the produced file in Windows Explorer.
   - **Share** — opens the native Windows share sheet or copies the file path directly to your clipboard.

Content mode decides what goes into the file:

- `SUMMARY` — the stored summary of every chapter in the range that was summarized.
- `ORIGINAL` — the cleaned original chapter text of every scraped chapter in the range.
- `BOTH` — both summary and original text clearly delineated with section headings.

Chapters that lack the requested kind of content are skipped. If *nothing* in the range
qualifies, the export is refused with a clear message ("no chapters with … content in range").

## Where files land

Exports are written to:

```
%APPDATA%\NovelSummary\exports\
```

Filename pattern: `{title-slug}-j{job_id}-{yyyymmdd-HHMMSS}.{ext}` — the novel title as a
lowercase slug (max 60 characters), the job id, and a timestamp.

## Supported Export Formats (Export v2)

| Format | Engine / Technology | Features |
| --- | --- | --- |
| `EPUB` | EbookLib + XHTML 1.1 / EPUB 3.3 | Valid navigation document (`nav.xhtml`), legacy NCX (`toc.ncx`), cover embedding, volume grouping (`epub.Section`), Schema.org accessibility metadata (`accessMode`, `accessibilityFeature`, `accessibilitySummary`), and zero epubcheck errors. |
| `PDF` | Playwright `page.pdf()` (System Edge/Chrome) | Zero external GTK runtime dependency. Print-optimized HTML/CSS with running headers, page numbers, dynamic two-pass TOC with page numbers, and `@page` margins. Safe across headless environments. |
| `MARKDOWN` | Native single-file `.md` | Self-contained Markdown file with document header, anchor-linked table of contents, volume headings, BOTH mode blocks, and reader notes/highlights. |
| `HTML` | Native single-file `.html` | Self-contained HTML file with embedded responsive CSS, dark/light theme support, table of contents, and optional reader notes and highlights. |
| `TXT` | Native plain UTF-8 text | UTF-8 encoded text with configurable title headers, chapter templates, and separators. |

### Reading and verifying the files

- **EPUB in Calibre / e-Readers**: passes standard EPUB 3 validators (`epubcheck.jar`) with 0 errors and 0 warnings.
- **PDF in Edge/Chrome/Acrobat**: generated using the system Edge/Chrome browser via Playwright. Two-pass page numbering ensures table of contents page links match the physical PDF page numbers accurately.
- **Markdown**: opens in Obsidian, VS Code, or any Markdown viewer with working anchor links.
- **HTML**: double-click to view instantly in any web browser without needing an internet connection.
- **TXT**: opens anywhere with UTF-8 encoding.

## Exporting without AI involvement

Set the job's output mode to `Original` (see `01-adding-a-novel.md`), then export with content
mode `Original text`. You get a clean offline copy of the novel itself — no chat quota spent.
