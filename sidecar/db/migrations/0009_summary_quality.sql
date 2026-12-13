-- v8 -> v9: summary quality & prompt engineering (Phase 4).
--
-- Additive only: per-novel quality settings, user-written glossary terms and
-- an append-only version history for chapter summaries. Existing novels and
-- chapters keep their data; the new columns carry defaults whose behaviour
-- matches the previous build (built-in "standard" preset, glossary off).
ALTER TABLE novels ADD COLUMN prompt_preset TEXT;
ALTER TABLE novels ADD COLUMN output_language TEXT;
ALTER TABLE novels ADD COLUMN summary_length TEXT;
ALTER TABLE novels ADD COLUMN glossary_enabled INTEGER NOT NULL DEFAULT 0;
ALTER TABLE novels ADD COLUMN batching_enabled INTEGER NOT NULL DEFAULT 0;
ALTER TABLE novels ADD COLUMN split_long_chapters INTEGER NOT NULL DEFAULT 1;

-- A glossary term is either auto-extracted from a summary (0) or typed by the
-- user in the static glossary (1). User terms are injected first and are
-- never regenerated away.
ALTER TABLE glossary ADD COLUMN user_defined INTEGER NOT NULL DEFAULT 0;

-- A one-off regeneration may use a different preset than the novel's. The
-- runner reads this column; NULL means "use the novel/setting preset".
ALTER TABLE jobs ADD COLUMN prompt_preset TEXT;

-- One row per generation of a chapter summary. The ACTIVE summary stays in
-- chapters.summary_text/summary_html (frozen contract); this table keeps the
-- history so regenerate/compare never destroys an earlier answer.
CREATE TABLE IF NOT EXISTS summary_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chapter_id INTEGER NOT NULL REFERENCES chapters(id),
  novel_id INTEGER NOT NULL,
  chapter_index INTEGER NOT NULL,
  preset TEXT NOT NULL DEFAULT 'standard',
  version INTEGER NOT NULL,
  summary_text TEXT NOT NULL,
  summary_html TEXT,
  -- Optional output-contract blocks as JSON: {"key_events": [...],
  -- "characters": [...], "cliffhanger": "..."}.
  sections_json TEXT,
  source TEXT NOT NULL DEFAULT 'job',   -- job | regenerate | restore | merge
  rating INTEGER,                        -- 1 | -1 | NULL
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(chapter_id, version)
);
CREATE INDEX IF NOT EXISTS idx_summary_versions_chapter
  ON summary_versions(chapter_id, version DESC);
CREATE INDEX IF NOT EXISTS idx_summary_versions_novel
  ON summary_versions(novel_id, chapter_index);
