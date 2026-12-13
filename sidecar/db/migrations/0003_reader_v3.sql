-- v2 -> v3: reading_progress gains reading_mode in its unique key, plus reader_annotations.
CREATE TABLE reading_progress_v3 (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  novel_id INTEGER NOT NULL REFERENCES novels(id),
  chapter_index INTEGER NOT NULL,
  position REAL DEFAULT 0,
  reading_mode TEXT NOT NULL DEFAULT 'summary',
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(novel_id, chapter_index, reading_mode)
);

INSERT INTO reading_progress_v3 (id, novel_id, chapter_index, position, reading_mode, updated_at)
SELECT id, novel_id, chapter_index, position, 'summary', updated_at
FROM reading_progress;

DROP TABLE reading_progress;
ALTER TABLE reading_progress_v3 RENAME TO reading_progress;
CREATE INDEX IF NOT EXISTS idx_reading_progress_novel ON reading_progress(novel_id);

CREATE TABLE IF NOT EXISTS reader_annotations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  novel_id INTEGER NOT NULL REFERENCES novels(id),
  chapter_index INTEGER NOT NULL,
  kind TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'summary',
  color TEXT,
  start_offset INTEGER,
  end_offset INTEGER,
  excerpt TEXT,
  note TEXT,
  position REAL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_reader_annotations_novel ON reader_annotations(novel_id);
CREATE INDEX IF NOT EXISTS idx_reader_annotations_chapter ON reader_annotations(novel_id, chapter_index);
