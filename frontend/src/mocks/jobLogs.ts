/**
 * Mock job logs — info/warn/error entries, some tied to a chapter index.
 * Every job from mocks/jobs.ts has a representative history.
 */

import type { JobLog } from '../../../contracts/entities';

let nextLogId = 1;

function log(
  jobId: number,
  level: JobLog['level'],
  message: string,
  createdAt: string,
  chapterIndex: number | null = null,
): JobLog {
  const entry: JobLog = {
    id: nextLogId,
    job_id: jobId,
    level,
    message,
    chapter_index: chapterIndex,
    created_at: createdAt,
  };
  nextLogId += 1;
  return entry;
}

export const mockJobLogs: JobLog[] = [
  // Job 1 — DONE (novel 1, chapters 1-42, output BOTH)
  log(1, 'info', 'Job created for chapters 1–42 (output: BOTH).', '2026-10-06T09:10:00Z'),
  log(1, 'info', 'Scrape pass started: 42 chapters queued.', '2026-10-06T09:10:05Z'),
  log(1, 'info', 'Fetched "The Hidden Seal" (3,180 words).', '2026-10-06T09:14:00Z', 7),
  log(1, 'warn', 'Source responded slowly (4.8 s); slowing to min interval.', '2026-10-06T12:03:00Z', 12),
  log(1, 'error', 'Failed to fetch chapter 17: HTTP 403 Forbidden (3 retries).', '2026-10-07T10:22:00Z', 17),
  log(1, 'warn', 'Chapter 31 is behind a paywall; skipped per user setting.', '2026-10-07T14:40:00Z', 31),
  log(1, 'info', 'Summaries complete: 40/42 summarized, 1 failed, 1 skipped.', '2026-10-09T18:30:00Z', 42),
  log(1, 'info', 'Export EPUB written: exports/the-eternal-ascendant_1.epub (2.1 MB).', '2026-10-09T18:38:00Z'),
  log(1, 'info', 'Export PDF written: exports/the-eternal-ascendant_1.pdf (3.4 MB).', '2026-10-09T18:41:00Z'),
  log(1, 'info', 'Job completed.', '2026-10-09T18:42:00Z'),

  // Job 2 — SCRAPING (novel 2, chapters 1-40)
  log(2, 'info', 'Job created for chapters 1–40 (output: SUMMARY).', '2026-11-21T07:55:00Z'),
  log(2, 'info', 'Scrape pass started: 40 chapters queued.', '2026-11-21T07:55:04Z'),
  log(2, 'info', 'Fetched "The Broken Contract" (2,760 words).', '2026-11-21T08:02:00Z', 1),
  log(2, 'info', 'Fetched "The Crimson Ledger" (3,025 words).', '2026-11-21T08:24:00Z', 9),
  log(2, 'warn', 'Summary response looked unstable; re-polling (attempt 2/3).', '2026-11-21T08:51:00Z', 12),
  log(2, 'info', 'Rate limiter: 8 calls in window; cooling down 180 s.', '2026-11-21T09:00:00Z', 16),
  log(2, 'info', 'Cooldown finished; resuming scrape at chapter 17.', '2026-11-21T09:05:00Z', 17),

  // Job 3 — PAUSED (novel 1, chapters 43-80)
  log(3, 'info', 'Job created for chapters 43–80 (output: SUMMARY).', '2026-11-19T14:02:00Z'),
  log(3, 'info', 'Fetched "The Forsaken Crown" (2,940 words).', '2026-11-19T14:10:00Z', 43),
  log(3, 'info', 'Fetched "The Veiled Temple" (3,410 words).', '2026-11-19T14:33:00Z', 44),
  log(3, 'warn', 'Daily quota nearly reached (36/40 calls); pacing slower.', '2026-11-20T09:12:00Z', 50),
  log(3, 'info', 'Summarized "The Frozen Rift" (2,880 words).', '2026-11-20T10:58:00Z', 50),
  log(3, 'info', 'Paused by user; progress saved at chapter 51.', '2026-11-20T11:26:00Z', 51),

  // Job 4 — QUEUED (novel 3, chapters 232-240)
  log(4, 'info', 'Job created for chapters 232–240 (output: BOTH).', '2026-11-21T09:40:00Z'),
  log(4, 'info', 'Queued behind 1 running job (concurrency limit: 1).', '2026-11-21T09:40:01Z'),

  // Job 5 — FAILED (novel 2, chapters 41-85)
  log(5, 'info', 'Job created for chapters 41–85 (output: SUMMARY).', '2026-11-20T18:00:00Z'),
  log(5, 'info', 'Scrape pass started: 45 chapters queued.', '2026-11-20T18:00:03Z'),
  log(5, 'info', 'Fetched "The Golden Legacy" (3,110 words).', '2026-11-20T18:07:00Z', 41),
  log(5, 'error', 'Failed to fetch chapter 44: HTTP 403 Forbidden (3 retries).', '2026-11-20T18:14:00Z', 44),
  log(5, 'warn', 'Backing off 60 s before next attempt.', '2026-11-20T18:15:00Z', 44),
  log(5, 'error', 'Scrape aborted: source returned HTTP 403 for 3 consecutive chapters.', '2026-11-20T18:22:00Z', 44),
];

/** Logs for one job, newest first (drawer order). */
export function getMockJobLogs(jobId: number): JobLog[] {
  return mockJobLogs
    .filter((l) => l.job_id === jobId)
    .sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id);
}
