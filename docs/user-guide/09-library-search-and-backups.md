# Library, Global Search, and Backups

This guide covers the Phase 6 library management, full-text search, chapter bulk actions, and backup systems in NovelSummary.

---

## 1. Global Search (Ctrl+K)

NovelSummary includes a SQLite FTS5 full-text index across all your novel chapters, AI-generated summaries, source text, notes, and highlights.

- **Hotkey**: Press `Ctrl+K` anywhere in the app to open the Global Search Modal.
- **Dedicated View**: You can also navigate to **Search** from the sidebar for a full-page search interface.
- **Ranked Results & Snippets**: Results are ranked with BM25 scoring (highest relevance first) and display formatted snippets with `<mark>` query hits.
- **Filters**:
  - **Novel**: Search across all novels or narrow down to a single title.
  - **Chapter Range**: Specify Start Chapter and End Chapter (e.g. chapters 50–100).
  - **Summary Only**: Restrict results exclusively to AI-generated summary content.
  - **Include Notes & Highlights**: Search personal annotations and highlighted passages.
- **Instant Jump**: Click any search result or press `Enter` to open the reader directly at that chapter.

---

## 2. Library Organization & Shelves

Organize your growing library with custom shelves, statuses, and tags.

### Statuses
Filter your library with one click:
- **All**: View all novels.
- **Reading**: Currently active reading list.
- **On Hold**: Temporarily paused reading.
- **Completed**: Finished novels.

Change a novel's status at any time by clicking **Edit** on the novel card or detail page.

### Shelves / Collections
Group novels into custom shelves (e.g. *Favorites*, *Cultivation*, *Sci-Fi*, *Light Novels*):
1. In the Library toolbar, click **Shelves…**.
2. Enter a shelf name and optional description, then click **Add Shelf**.
3. Assign novels to one or more shelves via the **Edit Novel** dialog.
4. Filter the library by selecting any shelf from the dropdown.

### Tags
Assign `#tags` to novels (e.g. `fantasy`, `action`, `isekai`). The Library toolbar displays interactive tag chips for quick filtering across your collection.

### Grid & List Layout Toggle
Switch between the visual cover **Grid** view and the compact **List** view using the toolbar toggle. Your choice is automatically persisted.

### Sorting & Custom Reordering
Choose from multiple sorting modes:
- **Recently Read**: Sort by last-read timestamp.
- **Title (A-Z)**: Alphabetical sort.
- **Summary Progress**: Sort by percentage of summarized chapters.
- **Custom Order**: Manually arrange novel order using the `▲` and `▼` reorder buttons on cards.

---

## 3. Continue Reading Row

At the top of the Library, the **Continue Reading** section surfaces novels with recent progress. Click **Resume** to jump immediately into full-screen reading at your exact chapter.

---

## 4. Book Covers

Manage book covers effortlessly:
- **Automatic Fetching**: Scrapers and EPUB importers extract cover art automatically.
- **Local Upload**: Click **Cover** on a card or in the Edit dialog to upload a local PNG, JPEG, or WebP image.
- **Web URL**: Paste an image URL to download and cache cover art locally.
- **Remove**: One-click cover removal falls back to an elegant generated gradient tile.

---

## 5. Bulk Chapter Actions

Perform actions on multiple chapters simultaneously from the **Novel Detail** view:

1. Tick the checkboxes for the chapters you want to modify (or use the header checkbox to select all visible chapters).
2. The bulk action bar appears with options:
   - **Mark Read**: Marks selected chapters as read in the database.
   - **Mark Unread**: Clears read markers.
   - **Rescrape**: Re-enqueues chapters for web scraping (resets status to `PENDING`).
   - **Resummarize**: Re-enqueues chapters for AI summarization (resets status to `PENDING`).
   - **Delete**: Permanently removes selected chapter rows from the novel.

---

## 6. Backup & Restore

Protect your library data with point-in-time backups:

### One-Click Export
1. Go to **Settings → Backup & restore**.
2. (Optional) Check **Include cached files in zip**.
3. Click **Export Backup (.zip)**. A single zip file containing your SQLite database, settings, and covers will download with a timestamped filename (e.g. `novel-summary-backup-20261127_120000.zip`).

### One-Click Restore
1. In **Settings → Backup & restore**, choose your exported `.zip` file.
2. Click **Restore Library**.
3. The app replaces the database and settings using SQLite's live Online Backup API, guaranteeing byte-identical restoration without file-lock errors, and reloads the app.

### Automatic Weekly Backups
NovelSummary automatically checks and creates a rolling weekly backup of your database, retaining the last 4 weekly snapshots in your app data directory.
