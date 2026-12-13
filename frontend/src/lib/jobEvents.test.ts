import { describe, expect, it } from 'vitest';
import type { JobLog, JobWithProgress, JobWorkUnit } from '../../../contracts/entities';
import {
  applyJobEvent,
  initialJobEngineState,
  MAX_LOGS_PER_JOB,
  nextReconnectDelay,
  unitKey,
} from './jobEvents';

function makeJob(id: number, overrides: Partial<JobWithProgress> = {}): JobWithProgress {
  return {
    id,
    novel_id: 1,
    start_chapter_index: 1,
    end_chapter_index: 10,
    output_mode: 'SUMMARY',
    status: 'QUEUED',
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

function makeLog(id: number, jobId = 1): JobLog {
  return {
    id,
    job_id: jobId,
    level: 'info',
    message: `line ${id}`,
    chapter_index: null,
    created_at: '2026-01-01 00:00:00',
  };
}

describe('nextReconnectDelay', () => {
  it('backs off exponentially and caps at 30 s', () => {
    expect(nextReconnectDelay(0)).toBe(1000);
    expect(nextReconnectDelay(1)).toBe(2000);
    expect(nextReconnectDelay(2)).toBe(4000);
    expect(nextReconnectDelay(3)).toBe(8000);
    expect(nextReconnectDelay(4)).toBe(16_000);
    expect(nextReconnectDelay(5)).toBe(30_000);
    expect(nextReconnectDelay(50)).toBe(30_000);
    expect(nextReconnectDelay(-1)).toBe(1000);
  });
});

describe('applyJobEvent', () => {
  it('installs the snapshot newest job first', () => {
    const next = applyJobEvent(initialJobEngineState, {
      event: 'snapshot',
      data: { jobs: [makeJob(1), makeJob(3), makeJob(2)] },
    });
    expect(next.jobs.map((job) => job.id)).toEqual([3, 2, 1]);
  });

  it('replaces one job on job_update and appends unknown ones', () => {
    const base = applyJobEvent(initialJobEngineState, {
      event: 'snapshot',
      data: { jobs: [makeJob(1), makeJob(2)] },
    });
    const updated = applyJobEvent(base, {
      event: 'job_update',
      data: { job: makeJob(1, { status: 'INTERRUPTED', error_message: 'interrupted' }) },
    });
    expect(updated.jobs.find((job) => job.id === 1)?.status).toBe('INTERRUPTED');
    expect(updated.jobs).toHaveLength(2);

    const added = applyJobEvent(updated, {
      event: 'job_update',
      data: { job: makeJob(9) },
    });
    expect(added.jobs[0].id).toBe(9);
  });

  it('prepends log lines per job and caps the buffer', () => {
    let state = initialJobEngineState;
    for (let id = 1; id <= MAX_LOGS_PER_JOB + 5; id += 1) {
      state = applyJobEvent(state, {
        event: 'job_log',
        data: { job_id: 1, log: makeLog(id) },
      });
    }
    const logs = state.logs.get(1) ?? [];
    expect(logs).toHaveLength(MAX_LOGS_PER_JOB);
    expect(logs[0].id).toBe(MAX_LOGS_PER_JOB + 5); // newest first

    const other = applyJobEvent(state, {
      event: 'job_log',
      data: { job_id: 2, log: makeLog(1, 2) },
    });
    expect(other.logs.get(2)).toHaveLength(1);
    expect(other.logs.get(1)).toHaveLength(MAX_LOGS_PER_JOB);
  });

  it('tracks work units by job and chapter', () => {
    const unit: JobWorkUnit = {
      job_id: 4,
      novel_id: 1,
      chapter_index: 7,
      state: 'summarizing',
      attempts: 1,
      error_code: null,
      error_message: null,
      started_at: null,
      finished_at: null,
      updated_at: '2026-01-01 00:00:01',
    };
    const state = applyJobEvent(initialJobEngineState, {
      event: 'chapter_update',
      data: unit as unknown as Record<string, unknown>,
    });
    expect(state.units.get(unitKey(4, 7))?.state).toBe('summarizing');
  });

  it('ignores heartbeats and malformed frames', () => {
    const state = applyJobEvent(initialJobEngineState, {
      event: 'snapshot',
      data: { jobs: [makeJob(1)] },
    });
    expect(applyJobEvent(state, { event: 'heartbeat', data: {} })).toBe(state);
    expect(applyJobEvent(state, { event: 'job_log', data: {} })).toBe(state);
    expect(
      applyJobEvent(state, { event: 'chapter_update', data: { chapter_index: 1 } }),
    ).toBe(state);
  });
});
