-- Migration 0062: Add read_at timestamp to chapters for read-state tracking and sorting.
ALTER TABLE chapters ADD COLUMN read_at TEXT;
