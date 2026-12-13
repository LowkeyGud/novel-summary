-- v3 -> v4: jobs.origin ('job' | 'reader') additive column with default.
ALTER TABLE jobs ADD COLUMN origin TEXT NOT NULL DEFAULT 'job';
