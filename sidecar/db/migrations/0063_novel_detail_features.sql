-- Migration 0063: Novel detail overhaul features (stars, notes, scratchpad, defaults, reading sessions).
ALTER TABLE chapters ADD COLUMN is_starred INTEGER NOT NULL DEFAULT 0;
ALTER TABLE chapters ADD COLUMN notes TEXT;

ALTER TABLE novels ADD COLUMN story_so_far TEXT;
ALTER TABLE novels ADD COLUMN default_preset_id TEXT;
ALTER TABLE novels ADD COLUMN default_language TEXT;
ALTER TABLE novels ADD COLUMN default_lanes INTEGER;
ALTER TABLE novels ADD COLUMN last_read_chapter_id INTEGER;

CREATE TABLE IF NOT EXISTS reading_sessions (
    id TEXT PRIMARY KEY,
    novel_id INTEGER NOT NULL,
    chapter_id INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL DEFAULT 0,
    words_read INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reading_sessions_novel ON reading_sessions(novel_id, started_at DESC);
