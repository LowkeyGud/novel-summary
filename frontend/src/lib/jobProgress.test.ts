import { describe, expect, it } from 'vitest';
import type { JobWithProgress } from '../../../contracts/entities';
import { jobProgress } from './jobProgress';

function makeJob(overrides: Partial<JobWithProgress> = {}): JobWithProgress {
  return {
    id: 1,
    novel_id: 1,
    start_chapter_index: 1,
    end_chapter_index: 10,
    output_mode: 'SUMMARY',
    status: 'SCRAPING',
    current_chapter_index: null,
    current_phase: null,
    error_message: null,
    created_at: '2026-01-01 00:00:00',
    updated_at: '2026-01-01 00:00:00',
    novel_title: 'Novel',
    chapters_total: 10,
    chapters_done: 0,
    ...overrides,
  };
}

describe('jobProgress', () => {
  it('uses the work-unit counters for ORIGINAL jobs', () => {
    const job = makeJob({
      output_mode: 'ORIGINAL',
      chapters_done: 0,
      chapters_total: 10,
      units_done: 4,
      units_total: 10,
    });
    expect(jobProgress(job)).toEqual({ done: 4, total: 10, label: '4 / 10 scraped' });
  });

  it('falls back to the range counters for ORIGINAL jobs before units exist', () => {
    const job = makeJob({
      output_mode: 'ORIGINAL',
      chapters_done: 0,
      chapters_total: 10,
      units_done: 0,
      units_total: 0,
    });
    expect(jobProgress(job)).toEqual({ done: 0, total: 10, label: '0 / 10' });
  });

  it('falls back for ORIGINAL payloads without unit fields', () => {
    const job = makeJob({ output_mode: 'ORIGINAL', chapters_done: 2, chapters_total: 8 });
    expect(jobProgress(job)).toEqual({ done: 2, total: 8, label: '2 / 8' });
  });

  it('keeps the summarized-chapter counters for SUMMARY jobs', () => {
    const job = makeJob({ output_mode: 'SUMMARY', chapters_done: 3, units_done: 7, units_total: 10 });
    expect(jobProgress(job)).toEqual({ done: 3, total: 10, label: '3 / 10' });
  });

  it('keeps the summarized-chapter counters for BOTH jobs', () => {
    const job = makeJob({ output_mode: 'BOTH', chapters_done: 5, units_done: 8, units_total: 10 });
    expect(jobProgress(job)).toEqual({ done: 5, total: 10, label: '5 / 10' });
  });

  it('handles an empty range without dividing', () => {
    const job = makeJob({ chapters_done: 0, chapters_total: 0 });
    expect(jobProgress(job)).toEqual({ done: 0, total: 0, label: '0 / 0' });
  });
});
