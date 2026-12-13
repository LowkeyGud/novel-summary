import { describe, it, expect } from 'vitest';
import type { Chapter, Job } from '../../../contracts/entities';
import {
  failedChapters,
  groupFailures,
  humanMessage,
  parseStableCode,
  pickRetryJob,
} from './errorCodes';

function makeChapter(chapter_index: number, overrides: Partial<Chapter> = {}): Chapter {
  return {
    id: chapter_index,
    novel_id: 1,
    chapter_index,
    title: null,
    source_url: null,
    raw_html_path: null,
    cleaned_text: null,
    word_count: null,
    scrape_status: 'SCRAPED',
    summary_status: 'PENDING',
    summary_text: null,
    summary_html: null,
    summarized_at: null,
    error_code: null,
    error_message: null,
    ...overrides,
  };
}

function makeJob(id: number, overrides: Partial<Job> = {}): Job {
  return {
    id,
    novel_id: 1,
    start_chapter_index: 1,
    end_chapter_index: 10,
    output_mode: 'SUMMARY',
    status: 'FAILED',
    current_chapter_index: null,
    current_phase: null,
    error_message: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('parseStableCode', () => {
  it('extracts a known stable prefix from error_message', () => {
    const chapter = makeChapter(1, {
      error_code: 'EXTRACT_EMPTY',
      error_message: "selectors_stale: no configured 'input' selector matched",
    });
    expect(parseStableCode(chapter)).toBe('selectors_stale');
  });

  it('returns null when the message carries no prefix (frozen error_code is not a stable code)', () => {
    const chapter = makeChapter(1, {
      error_code: 'VALIDATION_LENGTH',
      error_message: 'summary exceeded the configured length cap',
    });
    expect(parseStableCode(chapter)).toBeNull();
  });

  it('returns null for a prefix-shaped token outside the stable vocabulary', () => {
    const chapter = makeChapter(1, {
      error_code: 'VALIDATION_ERROR_MARKER',
      error_message: 'marker_detected: output still contains the error marker',
    });
    expect(parseStableCode(chapter)).toBeNull();
  });

  it('returns null for uppercase (frozen-style) prefixes', () => {
    const chapter = makeChapter(1, {
      error_code: 'EXTRACT_TIMEOUT',
      error_message: 'EXTRACT_TIMEOUT: chapter took too long',
    });
    expect(parseStableCode(chapter)).toBeNull();
  });

  it('returns null when there is no error_message', () => {
    const chapter = makeChapter(1, { error_code: 'EXTRACT_EMPTY', error_message: null });
    expect(parseStableCode(chapter)).toBeNull();
  });
});

describe('humanMessage', () => {
  it('returns the exact spec strings for the five dedicated codes', () => {
    expect(humanMessage('login_required')).toBe(
      'Your AI site requires sign-in. Open the site in the browser, sign in, then resume.',
    );
    expect(humanMessage('captcha_required')).toBe(
      'A CAPTCHA appeared. Solve it manually in the browser, then resume.',
    );
    expect(humanMessage('selectors_stale')).toBe(
      'The AI site layout changed. Run the selector doctor and update the selectors in Settings.',
    );
    expect(humanMessage('quota_exceeded')).toBe(
      'Daily chat quota reached. Resume tomorrow or raise the quota in Settings.',
    );
    expect(humanMessage('circuit_open')).toBe(
      'Paused after 3 consecutive failures. Fix the cause, then resume.',
    );
  });

  it('returns a non-empty actionable line for the generic codes', () => {
    for (const code of [
      'access_blocked',
      'timeout',
      'empty_response',
      'validation_failed',
      'browser_unavailable',
    ]) {
      expect(humanMessage(code).length).toBeGreaterThan(0);
    }
  });

  it('falls back to a generic line for unknown codes', () => {
    expect(humanMessage('something_new')).toBe(
      'An unrecognized error occurred. Retry the failed chapters.',
    );
  });
});

describe('failedChapters', () => {
  it('keeps chapters failed at scrape OR summary, preserving order', () => {
    const chapters = [
      makeChapter(1, { summary_status: 'FAILED' }),
      makeChapter(2, { scrape_status: 'SCRAPED', summary_status: 'SUMMARIZED' }),
      makeChapter(3, { scrape_status: 'FAILED', summary_status: 'SKIPPED' }),
    ];
    expect(failedChapters(chapters).map((c) => c.chapter_index)).toEqual([1, 3]);
  });
});

describe('groupFailures', () => {
  it('returns no groups when nothing failed', () => {
    const chapters = [
      makeChapter(1, { summary_status: 'SUMMARIZED' }),
      makeChapter(2, { scrape_status: 'PENDING' }),
    ];
    expect(groupFailures(chapters)).toEqual([]);
  });

  it('groups by stable code in first-appearance order, ascending chapter_index inside each group', () => {
    const chapters = [
      makeChapter(5, { scrape_status: 'FAILED', error_message: 'timeout: response not detected within 180000 ms' }),
      makeChapter(2, { summary_status: 'FAILED', error_message: "selectors_stale: no configured 'input' selector matched" }),
      makeChapter(9, { scrape_status: 'FAILED', error_message: 'timeout: response not detected within 180000 ms' }),
      makeChapter(3, { summary_status: 'FAILED', error_message: "selectors_stale: no configured 'input' selector matched" }),
    ];
    const groups = groupFailures(chapters);
    expect(groups.map((g) => g.code)).toEqual(['timeout', 'selectors_stale']);
    expect(groups[0]?.chapters.map((c) => c.chapter_index)).toEqual([5, 9]);
    expect(groups[1]?.chapters.map((c) => c.chapter_index)).toEqual([2, 3]);
  });

  it('sorts the null-code group last', () => {
    const chapters = [
      makeChapter(1, { scrape_status: 'FAILED', error_message: 'unrecognized failure without a prefix' }),
      makeChapter(2, { summary_status: 'FAILED', error_message: 'quota_exceeded: daily chat quota reached' }),
      makeChapter(4, { scrape_status: 'FAILED', error_message: null }),
    ];
    const groups = groupFailures(chapters);
    expect(groups.map((g) => g.code)).toEqual(['quota_exceeded', null]);
    expect(groups[1]?.chapters.map((c) => c.chapter_index)).toEqual([1, 4]);
  });

  it('ignores healthy chapters', () => {
    const chapters = [
      makeChapter(1, { summary_status: 'SUMMARIZED', error_message: null }),
      makeChapter(2, { scrape_status: 'FAILED', error_message: 'timeout: slow' }),
    ];
    const groups = groupFailures(chapters);
    expect(groups).toHaveLength(1);
    expect(groups[0]?.code).toBe('timeout');
  });
});

describe('pickRetryJob', () => {
  const failed = [
    makeChapter(3, { scrape_status: 'FAILED', error_message: 'timeout: slow' }),
    makeChapter(7, { summary_status: 'FAILED', error_message: 'quota_exceeded: quota' }),
  ];

  it('returns null when nothing failed', () => {
    expect(pickRetryJob([makeJob(1)], 1, [])).toBeNull();
  });

  it('picks the highest-id job whose range covers the failed range', () => {
    const jobs = [
      makeJob(2, { start_chapter_index: 1, end_chapter_index: 10 }),
      makeJob(5, { start_chapter_index: 1, end_chapter_index: 20 }),
      makeJob(9, { start_chapter_index: 30, end_chapter_index: 40 }),
    ];
    expect(pickRetryJob(jobs, 1, failed)).toEqual({ kind: 'retry', job: jobs[1] });
  });

  it('ignores jobs of other novels and non-covering ranges', () => {
    const jobs = [
      makeJob(2, { novel_id: 7, start_chapter_index: 1, end_chapter_index: 10 }),
      makeJob(3, { start_chapter_index: 3, end_chapter_index: 5 }),
    ];
    expect(pickRetryJob(jobs, 1, failed)).toEqual({ kind: 'create', start: 3, end: 7 });
  });

  it('falls back to creating a job spanning exactly the failed range', () => {
    const failedSparse = [
      makeChapter(4, { scrape_status: 'FAILED' }),
      makeChapter(5, { scrape_status: 'FAILED' }),
      makeChapter(11, { summary_status: 'FAILED' }),
    ];
    expect(pickRetryJob([], 1, failedSparse)).toEqual({ kind: 'create', start: 4, end: 11 });
  });
});
