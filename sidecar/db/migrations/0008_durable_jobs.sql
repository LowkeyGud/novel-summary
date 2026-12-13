-- v7 -> v8: durable job engine (Phase 3).
--
-- jobs gains queue priority, the "run when I'm away" flag and the
-- auto-resume timestamp. Every column is additive with a default, so
-- existing rows (and existing user data) keep working untouched.
ALTER TABLE jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN run_when_away INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN resume_after TEXT;

-- One persisted work unit per job chapter. Written BEFORE and AFTER every
-- pipeline step so a killed sidecar resumes at the exact chapter without
-- duplicate work. UNIQUE(job_id, chapter_index) makes the writes idempotent.
CREATE TABLE IF NOT EXISTS job_chapters (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  novel_id INTEGER NOT NULL,
  chapter_index INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending',
    -- pending | scraping | scraped | summarizing | done | failed | skipped
  attempts INTEGER NOT NULL DEFAULT 0,
  error_code TEXT,
  error_message TEXT,
  started_at TEXT,
  finished_at TEXT,
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(job_id, chapter_index)
);
CREATE INDEX IF NOT EXISTS idx_job_chapters_state
  ON job_chapters(job_id, state);
