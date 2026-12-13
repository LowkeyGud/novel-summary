-- ============================================================================
-- NovelSummary — FROZEN SQLite schema (Phase 0 contract)
--
-- Owner: Foundation Architect. Phase 1 agents must NOT edit this file.
--
-- Apply strategy: sidecar/db/connection.py::init_db() runs this script exactly
--   once, guarded by PRAGMA user_version (0 = not applied), then the script
--   itself stamps user_version = 1 at the bottom.
-- Runtime pragmas are enforced on EVERY connection by the connection layer
--   (journal_mode = WAL, foreign_keys = ON, busy_timeout = 5000,
--    synchronous = NORMAL). They cannot be set persistently here.
-- Timestamps: UTC TEXT via datetime('now').
-- All enum values mirror contracts/entities.ts and contracts/entities.py
--   byte-for-byte.
-- ============================================================================

-- ---------------------------------------------------------------------------
-- novels — one row per tracked webnovel
-- ---------------------------------------------------------------------------
CREATE TABLE novels (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  author TEXT,
  source_url TEXT NOT NULL UNIQUE,
  cover_path TEXT,
  language TEXT DEFAULT 'en',
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------------
-- chapters — one row per chapter of a novel
-- ---------------------------------------------------------------------------
CREATE TABLE chapters (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  novel_id INTEGER NOT NULL REFERENCES novels(id),
  chapter_index INTEGER NOT NULL,
  title TEXT,
  source_url TEXT,
  raw_html_path TEXT,
  cleaned_text TEXT,
  word_count INTEGER,
  scrape_status TEXT NOT NULL DEFAULT 'PENDING',
    -- PENDING | SCRAPED | FAILED | SKIPPED
  summary_status TEXT NOT NULL DEFAULT 'PENDING',
    -- PENDING | SUMMARIZED | FAILED | SKIPPED
  summary_text TEXT,
  summary_html TEXT,
    -- v2 (additive): sanitized rich HTML of the AI response (headings,
    -- lists, bold, ...) captured verbatim from the chat site's rendered
    -- DOM. NULL for chapters summarized before rich capture existed.
  summarized_at TEXT,
  error_code TEXT,
  error_message TEXT,
  UNIQUE(novel_id, chapter_index)
);

-- ---------------------------------------------------------------------------
-- jobs — scrape+summarize+export pipeline runs
-- ---------------------------------------------------------------------------
CREATE TABLE jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  novel_id INTEGER NOT NULL REFERENCES novels(id),
  start_chapter_index INTEGER NOT NULL,
  end_chapter_index INTEGER NOT NULL,
  output_mode TEXT NOT NULL,
    -- SUMMARY | ORIGINAL | BOTH
  status TEXT NOT NULL DEFAULT 'QUEUED',
    -- QUEUED | SCRAPING | SUMMARIZING | EXPORTING | DONE | PAUSED | FAILED | CANCELLED
  current_chapter_index INTEGER,
  current_phase TEXT,
  error_message TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------------
-- exports — generated EPUB/PDF/TXT artifacts
-- ---------------------------------------------------------------------------
CREATE TABLE exports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  format TEXT NOT NULL,        -- EPUB | PDF | TXT
  content_mode TEXT NOT NULL,  -- SUMMARY | ORIGINAL
  file_path TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------------
-- glossary — consistency memory (characters, places, items, concepts)
-- ---------------------------------------------------------------------------
CREATE TABLE glossary (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  novel_id INTEGER NOT NULL REFERENCES novels(id),
  term TEXT NOT NULL,
  definition TEXT,
  term_type TEXT,              -- character | place | item | concept (free text)
  first_seen_chapter INTEGER,
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(novel_id, term)
);

-- ---------------------------------------------------------------------------
-- job_logs — per-job structured log lines surfaced in the Queue view
-- ---------------------------------------------------------------------------
CREATE TABLE job_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  level TEXT NOT NULL,         -- info | warn | error
  message TEXT NOT NULL,
  chapter_index INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------------
-- settings — key-value store, value is a JSON-encoded string
-- ---------------------------------------------------------------------------
CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL          -- JSON string
);

-- ---------------------------------------------------------------------------
-- reading_progress — in-app reader position per novel/chapter/reading mode
--   v3 (additive rebuild): reading_mode joins the unique key so the summary
--   and the original pane keep INDEPENDENT positions for the same chapter
--   (existing v1/v2 rows migrate as reading_mode='summary').
-- ---------------------------------------------------------------------------
CREATE TABLE reading_progress (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  novel_id INTEGER NOT NULL REFERENCES novels(id),
  chapter_index INTEGER NOT NULL,
  position REAL DEFAULT 0,
  reading_mode TEXT NOT NULL DEFAULT 'summary',
    -- summary | original  (which pane the position belongs to)
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(novel_id, chapter_index, reading_mode)
);

CREATE INDEX idx_reading_progress_novel ON reading_progress(novel_id);

-- ---------------------------------------------------------------------------
-- reader_annotations — bookmarks, highlights and notes saved from the reader
--   v3 (additive): one row per saved annotation. Character offsets anchor a
--   highlight/note into the pane's PLAIN text (immutable once scraped/
--   summarized); excerpt keeps the quoted passage for display + integrity.
-- ---------------------------------------------------------------------------
CREATE TABLE reader_annotations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  novel_id INTEGER NOT NULL REFERENCES novels(id),
  chapter_index INTEGER NOT NULL,
  kind TEXT NOT NULL,
    -- bookmark | highlight | note
  mode TEXT NOT NULL DEFAULT 'summary',
    -- summary | original  (which pane the annotation anchors into)
  color TEXT,
    -- highlight color key (yellow | green | blue | pink | purple); bookmarks/notes NULL
  start_offset INTEGER,
    -- char offset of the anchor start into the pane text (highlights/notes)
  end_offset INTEGER,
    -- char offset one past the anchor end (highlights/notes)
  excerpt TEXT,
    -- the anchored passage verbatim (highlight/note display + integrity)
  note TEXT,
    -- note body (kind='note'; optional caption on bookmarks)
  position REAL DEFAULT 0,
    -- scroll fraction snapshot (bookmarks; also notes without a selection)
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX idx_reader_annotations_novel ON reader_annotations(novel_id);
CREATE INDEX idx_reader_annotations_chapter
  ON reader_annotations(novel_id, chapter_index);

-- ---------------------------------------------------------------------------
-- Full-text search over chapter title, summary and cleaned original text.
-- External-content FTS5 table kept in sync by the triggers below.
-- ---------------------------------------------------------------------------
CREATE VIRTUAL TABLE chapters_fts USING fts5(
  title, summary_text, cleaned_text,
  content='chapters', content_rowid='id'
);

CREATE TRIGGER chapters_fts_ai AFTER INSERT ON chapters BEGIN
  INSERT INTO chapters_fts(rowid, title, summary_text, cleaned_text)
  VALUES (new.id, new.title, new.summary_text, new.cleaned_text);
END;

CREATE TRIGGER chapters_fts_ad AFTER DELETE ON chapters BEGIN
  INSERT INTO chapters_fts(chapters_fts, rowid, title, summary_text, cleaned_text)
  VALUES ('delete', old.id, old.title, old.summary_text, old.cleaned_text);
END;

CREATE TRIGGER chapters_fts_au AFTER UPDATE ON chapters BEGIN
  INSERT INTO chapters_fts(chapters_fts, rowid, title, summary_text, cleaned_text)
  VALUES ('delete', old.id, old.title, old.summary_text, old.cleaned_text);
  INSERT INTO chapters_fts(rowid, title, summary_text, cleaned_text)
  VALUES (new.id, new.title, new.summary_text, new.cleaned_text);
END;

-- ---------------------------------------------------------------------------
-- Indexes (required by the Phase 0 spec)
-- ---------------------------------------------------------------------------
CREATE INDEX idx_chapters_novel_chapter ON chapters(novel_id, chapter_index);
  -- NOTE: UNIQUE(novel_id, chapter_index) already provides this index; this
  -- named index is kept anyway to satisfy the frozen contract literally.
CREATE INDEX idx_chapters_summary_status ON chapters(summary_status);
CREATE INDEX idx_jobs_status ON jobs(status);
CREATE INDEX idx_job_logs_job_created ON job_logs(job_id, created_at);

-- ---------------------------------------------------------------------------
-- Seed defaults.
-- The value below MUST stay identical to contracts/summarizer-config.json
-- (single quotes are doubled for the SQL literal).
-- ---------------------------------------------------------------------------
INSERT OR IGNORE INTO settings(key, value) VALUES (
  'summarizer.provider',
  '{"name":"user-custom-chat","url":"https://user-ai-site.example.com","selectors":{"input":"textarea, [contenteditable=''true'']","send_button":"button[type=''submit''], button[aria-label*=''Send'']","response_container":"[data-message-author-role=''assistant''], .assistant-message","stop_button":"button[aria-label*=''Stop'']","new_chat_button":"a[href=''/new''], button[aria-label*=''New chat'']","login_indicator":".user-avatar, [data-testid=''profile'']"},"timing":{"min_interval_seconds":20,"cooldown_calls":8,"cooldown_seconds":180,"daily_quota":40,"response_stability_polls":3}}'
);

-- ---------------------------------------------------------------------------
-- Stamp schema version — keep this the LAST statement in the file.
-- v2 (additive): chapters.summary_html — rich HTML of the AI response.
-- v3 (additive): reading_progress.reading_mode joins the unique key (table
--   rebuild migration) + the reader_annotations table (bookmarks,
--   highlights, notes).
-- Existing databases are migrated in place by
-- sidecar/db/connection.py::init_db.
-- ---------------------------------------------------------------------------
PRAGMA user_version = 3;
