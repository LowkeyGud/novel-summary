-- Migration 0010: Phase 6 Library and Search
-- Additive columns on novels: status, sort_order, tags
-- Additive column on chapters: is_read
-- Additive tables: collections, novel_collections
-- Additive FTS5 table: annotations_fts with sync triggers

ALTER TABLE novels ADD COLUMN status TEXT NOT NULL DEFAULT 'reading';
ALTER TABLE novels ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0;
ALTER TABLE novels ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';

ALTER TABLE chapters ADD COLUMN is_read INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS collections (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  description TEXT,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS novel_collections (
  novel_id INTEGER NOT NULL REFERENCES novels(id) ON DELETE CASCADE,
  collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  PRIMARY KEY (novel_id, collection_id)
);
CREATE INDEX IF NOT EXISTS idx_novel_collections_collection ON novel_collections(collection_id);

CREATE VIRTUAL TABLE IF NOT EXISTS annotations_fts USING fts5(
  excerpt,
  note,
  content='reader_annotations',
  content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS annotations_fts_ai AFTER INSERT ON reader_annotations BEGIN
  INSERT INTO annotations_fts(rowid, excerpt, note)
  VALUES (new.id, COALESCE(new.excerpt, ''), COALESCE(new.note, ''));
END;

CREATE TRIGGER IF NOT EXISTS annotations_fts_ad AFTER DELETE ON reader_annotations BEGIN
  INSERT INTO annotations_fts(annotations_fts, rowid, excerpt, note)
  VALUES ('delete', old.id, COALESCE(old.excerpt, ''), COALESCE(old.note, ''));
END;

CREATE TRIGGER IF NOT EXISTS annotations_fts_au AFTER UPDATE ON reader_annotations BEGIN
  INSERT INTO annotations_fts(annotations_fts, rowid, excerpt, note)
  VALUES ('delete', old.id, COALESCE(old.excerpt, ''), COALESCE(old.note, ''));
  INSERT INTO annotations_fts(rowid, excerpt, note)
  VALUES (new.id, COALESCE(new.excerpt, ''), COALESCE(new.note, ''));
END;

INSERT OR IGNORE INTO annotations_fts(rowid, excerpt, note)
SELECT id, COALESCE(excerpt, ''), COALESCE(note, '') FROM reader_annotations;
