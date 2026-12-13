-- v1 -> v2: add rich HTML summary column on chapters (additive, nullable).
ALTER TABLE chapters ADD COLUMN summary_html TEXT;
