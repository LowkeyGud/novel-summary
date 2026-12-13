/**
 * Error-code helpers for the failed-chapter UX (Phase 2-C).
 *
 * WHY two vocabularies:
 *  - `chapters.error_code` is the FROZEN chapter-level classification
 *    (EXTRACT_EMPTY | EXTRACT_TIMEOUT | VALIDATION_LENGTH |
 *    VALIDATION_ERROR_MARKER). It never changes and says little about the
 *    root cause, so it is NOT used for grouping here.
 *  - When a known cause terminates a chapter, the runner prefixes
 *    `error_message` with a STABLE code, e.g.
 *    "selectors_stale: no configured 'input' selector matched". Stable codes
 *    are the user-actionable vocabulary this module parses and groups:
 *    login_required, captcha_required, access_blocked, selectors_stale,
 *    timeout, empty_response, validation_failed, quota_exceeded, circuit_open,
 *    browser_unavailable.
 *
 * With no stable prefix the UI falls back to showing the raw message (the
 * frozen code stays visible in the ChapterTable tooltip).
 */

import type { Chapter, Job } from '../../../contracts/entities';

/** Stable prefix codes the runner may write into error_message. */
const STABLE_CODES: ReadonlySet<string> = new Set([
  'login_required',
  'captcha_required',
  'access_blocked',
  'selectors_stale',
  'timeout',
  'empty_response',
  'validation_failed',
  'quota_exceeded',
  'circuit_open',
  'browser_unavailable',
]);

/** "code:" prefix at the very start of the message; code is lowercase/underscore. */
const STABLE_PREFIX_RE = /^([a-z_]+):/;

/**
 * Extract the stable code from the error_message prefix, or null when the
 * message carries no known stable prefix (frozen error_code is NOT a stable
 * code — do not map it here).
 */
export function parseStableCode(chapter: Chapter): string | null {
  const message = chapter.error_message;
  if (!message) return null;
  const match = STABLE_PREFIX_RE.exec(message);
  if (match && STABLE_CODES.has(match[1])) return match[1];
  return null;
}

/** Chapters that failed scraping OR summarizing, in their given order. */
export function failedChapters(chapters: Chapter[]): Chapter[] {
  return chapters.filter(
    (chapter) => chapter.scrape_status === 'FAILED' || chapter.summary_status === 'FAILED',
  );
}

export interface FailureGroup {
  /** Stable code, or null for failures with no recognizable prefix. */
  code: string | null;
  chapters: Chapter[];
}

/**
 * Group failed chapters by stable code, preserving first-appearance order;
 * each group keeps ascending chapter_index. The null-code group sorts last.
 */
export function groupFailures(chapters: Chapter[]): FailureGroup[] {
  const byCode = new Map<string | null, Chapter[]>();
  for (const chapter of failedChapters(chapters)) {
    const code = parseStableCode(chapter);
    const bucket = byCode.get(code);
    if (bucket) bucket.push(chapter);
    else byCode.set(code, [chapter]);
  }
  // Map keys are already in first-appearance order; a stable sort only moves
  // the (single) null-code group to the end.
  const ordered = [...byCode.keys()].sort((a, b) => {
    if (a === null) return 1;
    if (b === null) return -1;
    return 0;
  });
  return ordered.map((code) => ({
    code,
    chapters: (byCode.get(code) ?? []).sort((a, b) => a.chapter_index - b.chapter_index),
  }));
}

/**
 * Short actionable guidance per stable code. The five spec strings are
 * verbatim; the rest are this module's honest per-code lines.
 */
const HUMAN_MESSAGES: Record<string, string> = {
  login_required:
    'Your AI site requires sign-in. Open the site in the browser, sign in, then resume.',
  captcha_required: 'A CAPTCHA appeared. Solve it manually in the browser, then resume.',
  selectors_stale:
    'The AI site layout changed. Run the selector doctor and update the selectors in Settings.',
  quota_exceeded: 'Daily chat quota reached. Resume tomorrow or raise the quota in Settings.',
  circuit_open: 'Paused after 3 consecutive failures. Fix the cause, then resume.',
  access_blocked:
    'The site refused access. Check the URL and your network, then resume.',
  timeout: 'The site did not respond in time. Resume to retry the failed chapters.',
  empty_response:
    'The site returned an empty response. Resume to retry the failed chapters.',
  validation_failed:
    'The chapter content failed validation. Resume to retry the failed chapters.',
  browser_unavailable:
    'The browser could not start. Check the browser setup in Settings, then resume.',
};

/** Human guidance for a stable code; neutral fallback for unknown codes. */
export function humanMessage(code: string): string {
  return HUMAN_MESSAGES[code] ?? 'An unrecognized error occurred. Retry the failed chapters.';
}

// ---------------------------------------------------------------------------
// Retry decision (pure — unit-tested; the view only performs the IO)
// ---------------------------------------------------------------------------

/** What the view should do when the user clicks "Retry failed chapters". */
export type RetryPlan =
  | { kind: 'retry'; job: Job }
  | { kind: 'create'; start: number; end: number };

/**
 * Decide how to retry the failed range [minFailed, maxFailed]:
 *  - the latest job of this novel whose range covers it -> retry-failed on it;
 *  - otherwise a new job spanning exactly the failed range (the runner
 *    reprocesses failed chapters as part of the range).
 * Returns null only when there is nothing to retry.
 */
export function pickRetryJob(
  jobs: readonly Job[],
  novelId: number,
  failed: Chapter[],
): RetryPlan | null {
  if (failed.length === 0) return null;
  const indexes = failed.map((chapter) => chapter.chapter_index);
  const start = Math.min(...indexes);
  const end = Math.max(...indexes);
  const covering = jobs
    .filter(
      (job) =>
        job.novel_id === novelId &&
        job.start_chapter_index <= start &&
        job.end_chapter_index >= end,
    )
    .sort((a, b) => a.id - b.id);
  const latest = covering[covering.length - 1];
  if (latest) return { kind: 'retry', job: latest };
  return { kind: 'create', start, end };
}
