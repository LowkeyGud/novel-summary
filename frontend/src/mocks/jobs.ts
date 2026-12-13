/**
 * Mock jobs — 6 jobs covering QUEUED, SCRAPING, PAUSED, DONE, FAILED and an
 * ORIGINAL (scrape-only) run. `chapters_done` / the work-unit counters are
 * computed from the generated chapter mocks so numbers stay consistent with
 * the chapter tables by construction.
 */

import type { Job, JobStatus, JobWithProgress, OutputMode } from '../../../contracts/entities';
import { getMockChapters } from './chapters';
import { mockNovels } from './novels';

interface MockJobSeed {
  id: number;
  novel_id: number;
  start_chapter_index: number;
  end_chapter_index: number;
  output_mode: OutputMode;
  status: JobStatus;
  current_chapter_index: number | null;
  current_phase: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

const SEEDS: MockJobSeed[] = [
  {
    id: 1,
    novel_id: 1,
    start_chapter_index: 1,
    end_chapter_index: 42,
    output_mode: 'BOTH',
    status: 'DONE',
    current_chapter_index: null,
    current_phase: null,
    error_message: null,
    created_at: '2026-10-06T09:10:00Z',
    updated_at: '2026-10-09T18:42:00Z',
  },
  {
    id: 2,
    novel_id: 2,
    start_chapter_index: 1,
    end_chapter_index: 40,
    output_mode: 'SUMMARY',
    status: 'SCRAPING',
    current_chapter_index: 17,
    current_phase: 'scrape',
    error_message: null,
    created_at: '2026-11-21T07:55:00Z',
    updated_at: '2026-11-21T09:05:00Z',
  },
  {
    id: 3,
    novel_id: 1,
    start_chapter_index: 43,
    end_chapter_index: 80,
    output_mode: 'SUMMARY',
    status: 'PAUSED',
    current_chapter_index: 51,
    current_phase: 'summarize',
    error_message: null,
    created_at: '2026-11-19T14:02:00Z',
    updated_at: '2026-11-20T11:26:00Z',
  },
  {
    id: 4,
    novel_id: 3,
    start_chapter_index: 232,
    end_chapter_index: 240,
    output_mode: 'BOTH',
    status: 'QUEUED',
    current_chapter_index: null,
    current_phase: null,
    error_message: null,
    created_at: '2026-11-21T09:40:00Z',
    updated_at: '2026-11-21T09:40:00Z',
  },
  {
    id: 5,
    novel_id: 2,
    start_chapter_index: 41,
    end_chapter_index: 85,
    output_mode: 'SUMMARY',
    status: 'FAILED',
    current_chapter_index: 44,
    current_phase: 'scrape',
    error_message: 'Scrape aborted: source returned HTTP 403 for 3 consecutive chapters.',
    created_at: '2026-11-20T18:00:00Z',
    updated_at: '2026-11-20T18:22:00Z',
  },
  {
    id: 6,
    novel_id: 1,
    start_chapter_index: 1,
    end_chapter_index: 60,
    output_mode: 'ORIGINAL',
    status: 'SCRAPING',
    current_chapter_index: 46,
    current_phase: 'scrape',
    error_message: null,
    created_at: '2026-11-21T10:05:00Z',
    updated_at: '2026-11-21T10:32:00Z',
  },
];

function toJobWithProgress(seed: MockJobSeed): JobWithProgress {
  const novel = mockNovels.find((n) => n.id === seed.novel_id);
  const chapters = getMockChapters(seed.novel_id);
  const chaptersTotal = seed.end_chapter_index - seed.start_chapter_index + 1;
  const inRange = chapters.filter(
    (c) =>
      c.chapter_index >= seed.start_chapter_index && c.chapter_index <= seed.end_chapter_index,
  );
  const chaptersDone = inRange.filter((c) => c.summary_status === 'SUMMARIZED').length;
  // Work units mirror the durable engine: ORIGINAL chapters finish at scrape
  // time, SUMMARY/BOTH chapters at summarize time.
  const unitsTotal = inRange.length;
  const unitsDone = inRange.filter((c) =>
    seed.output_mode === 'ORIGINAL'
      ? c.scrape_status !== 'PENDING'
      : c.summary_status === 'SUMMARIZED' ||
        c.summary_status === 'SKIPPED' ||
        c.scrape_status === 'FAILED',
  ).length;

  return {
    ...seed,
    novel_title: novel?.title ?? null,
    chapters_total: chaptersTotal,
    chapters_done: chaptersDone,
    units_done: unitsDone,
    units_total: unitsTotal,
  };
}

export const mockJobs: JobWithProgress[] = SEEDS.map(toJobWithProgress);

let nextMockJobId = SEEDS.length + 1;

/** Create a queued mock job (used by dataService.createJob in mock mode). */
export function addMockJob(req: {
  novel_id: number;
  start_chapter_index: number;
  end_chapter_index: number;
  output_mode: OutputMode;
}): Job {
  const now = new Date().toISOString();
  const seed: MockJobSeed = {
    id: nextMockJobId,
    ...req,
    status: 'QUEUED',
    current_chapter_index: null,
    current_phase: null,
    error_message: null,
    created_at: now,
    updated_at: now,
  };
  nextMockJobId += 1;
  mockJobs.unshift(toJobWithProgress(seed));
  const job: Job = { ...seed };
  return job;
}

/** Mutate a mock job's status (pause/resume/cancel/retry in mock mode). */
export function setMockJobStatus(id: number, status: JobStatus, phase?: string): boolean {
  const job = mockJobs.find((j) => j.id === id);
  if (!job) return false;
  job.status = status;
  if (phase !== undefined) job.current_phase = phase;
  if (status === 'DONE' || status === 'CANCELLED') {
    job.current_chapter_index = null;
    job.current_phase = null;
  }
  job.error_message = status === 'FAILED' ? job.error_message : null;
  job.updated_at = new Date().toISOString();
  return true;
}
