-- v5 -> v6: Scraper v2 additive columns (new-chapter tracking, volumes, TOC diff, quality flags).
ALTER TABLE novels ADD COLUMN new_chapters_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE novels ADD COLUMN last_checked_at TEXT;
ALTER TABLE chapters ADD COLUMN volume TEXT;
ALTER TABLE chapters ADD COLUMN toc_changed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE chapters ADD COLUMN quality_flag TEXT;
