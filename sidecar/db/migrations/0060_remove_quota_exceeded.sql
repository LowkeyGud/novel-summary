-- Task 1 (Round 3): Remove rate-limit / daily-quota pausing.
-- Auto-resume any jobs paused with quota_exceeded.

UPDATE jobs
SET status = 'pending',
    error_message = NULL
WHERE status = 'paused'
  AND error_message LIKE 'quota_exceeded%';
