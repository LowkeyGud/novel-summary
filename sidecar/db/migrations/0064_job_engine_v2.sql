-- Job engine v2: immutable per-job config_snapshot, work-unit leases, and summary_attempts.

ALTER TABLE jobs ADD COLUMN config_snapshot TEXT;

ALTER TABLE job_chapters ADD COLUMN claimed_by_lane INTEGER;
ALTER TABLE job_chapters ADD COLUMN claim_expires_at TEXT;

CREATE TABLE IF NOT EXISTS summary_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    lane INTEGER,
    provider TEXT NOT NULL,
    profile_hash TEXT,
    prompt_hash TEXT,
    response_length INTEGER NOT NULL DEFAULT 0,
    validator_verdict TEXT,
    error_code TEXT,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    retry_index INTEGER NOT NULL DEFAULT 0,
    browser_trace_pointer TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_summary_attempts_job ON summary_attempts(job_id, id);

-- Tolerant migration of legacy quota_exceeded rows to retryable PAUSED state.
UPDATE jobs
   SET status = 'PAUSED',
       resume_after = NULL
 WHERE status = 'PAUSED'
   AND error_message LIKE 'quota_exceeded%';
