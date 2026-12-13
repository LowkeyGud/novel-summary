/**
 * jobEvents — the SSE client for the sidecar's durable job engine.
 *
 * Replaces polling: `GET /api/events` pushes a `snapshot` on connect and
 * `job_update` / `job_log` / `chapter_update` / `heartbeat` events after it
 * (see contracts/api-v1.yaml). The connection is opened with `EventSource`,
 * which cannot send an Authorization header, so the sidecar's bearer token
 * travels as `?token=` — the one route that accepts it.
 *
 * Reliability rules:
 *   - every (re)connect starts with a fresh `snapshot`, which is
 *     authoritative, so no event ever needs replaying;
 *   - a dropped connection is retried with exponential backoff
 *     ({@link nextReconnectDelay}) instead of EventSource's silent retry;
 *   - with no bootstrap (plain browser / mock mode) the client reports
 *     `offline` and never retries.
 *
 * The reducer ({@link applyJobEvent}) is pure so the whole event model is
 * unit-testable without a browser.
 */

import type { JobLog, JobWithProgress, JobWorkUnit } from '../../../contracts/entities';
import { getBootstrap } from './config';

export type JobEventName =
  | 'snapshot'
  | 'job_update'
  | 'job_log'
  | 'chapter_update'
  | 'heartbeat';

export interface JobStreamEvent {
  event: JobEventName;
  data: Record<string, unknown>;
}

export type JobStreamStatus = 'connecting' | 'live' | 'reconnecting' | 'offline';

export interface JobEngineState {
  jobs: JobWithProgress[];
  /** Newest-first per job, capped at {@link MAX_LOGS_PER_JOB}. */
  logs: Map<number, JobLog[]>;
  /** Keyed `${job_id}:${chapter_index}`. */
  units: Map<string, JobWorkUnit>;
}

export const MAX_LOGS_PER_JOB = 50;

export const initialJobEngineState: JobEngineState = {
  jobs: [],
  logs: new Map(),
  units: new Map(),
};

/** Reconnect delay: 1 s, 2 s, 4 s … capped at 30 s. */
export function nextReconnectDelay(attempt: number): number {
  const safe = Math.max(0, Math.min(attempt, 5));
  return Math.min(30_000, 1_000 * 2 ** safe);
}

export function unitKey(jobId: number, chapterIndex: number): string {
  return `${jobId}:${chapterIndex}`;
}

/** SSE URL for the sidecar's event stream (null when not connected). */
export function eventStreamUrl(): string | null {
  const bootstrap = getBootstrap();
  if (bootstrap === null) return null;
  return `http://127.0.0.1:${bootstrap.port}/api/events?token=${encodeURIComponent(
    bootstrap.token,
  )}`;
}

function sortJobs(jobs: JobWithProgress[]): JobWithProgress[] {
  return jobs.slice().sort((a, b) => b.id - a.id);
}

function mergeJob(jobs: JobWithProgress[], job: JobWithProgress): JobWithProgress[] {
  const index = jobs.findIndex((row) => row.id === job.id);
  if (index === -1) return sortJobs([...jobs, job]);
  const next = jobs.slice();
  next[index] = job;
  return next;
}

/**
 * Fold one stream event into the engine state. Pure; returns the SAME state
 * object when an event carries nothing new (React then skips the render).
 */
export function applyJobEvent(
  state: JobEngineState,
  event: JobStreamEvent,
): JobEngineState {
  switch (event.event) {
    case 'snapshot': {
      const jobs = Array.isArray(event.data.jobs)
        ? (event.data.jobs as unknown as JobWithProgress[])
        : [];
      return { ...state, jobs: sortJobs(jobs) };
    }
    case 'job_update': {
      const job = event.data.job as JobWithProgress | undefined;
      if (job === undefined) return state;
      return { ...state, jobs: mergeJob(state.jobs, job) };
    }
    case 'job_log': {
      const log = event.data.log as JobLog | undefined;
      if (log === undefined) return state;
      const previous = state.logs.get(log.job_id) ?? [];
      const nextLogs = [log, ...previous].slice(0, MAX_LOGS_PER_JOB);
      const logs = new Map(state.logs);
      logs.set(log.job_id, nextLogs);
      return { ...state, logs };
    }
    case 'chapter_update': {
      const unit = event.data as unknown as JobWorkUnit;
      if (typeof unit.job_id !== 'number' || typeof unit.chapter_index !== 'number') {
        return state;
      }
      const units = new Map(state.units);
      units.set(unitKey(unit.job_id, unit.chapter_index), unit);
      return { ...state, units };
    }
    case 'heartbeat':
      return state;
  }
}

export interface JobEventHandlers {
  onEvent: (event: JobStreamEvent) => void;
  onStatus: (status: JobStreamStatus) => void;
}

/**
 * Open the stream and keep it open. Returns an unsubscribe function that
 * closes the connection and cancels any pending reconnect.
 */
export function subscribeJobEvents(handlers: JobEventHandlers): () => void {
  const url = eventStreamUrl();
  if (url === null) {
    handlers.onStatus('offline');
    return () => undefined;
  }
  if (typeof EventSource === 'undefined') {
    handlers.onStatus('offline');
    return () => undefined;
  }

  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let attempt = 0;
  let closed = false;

  const names: JobEventName[] = [
    'snapshot',
    'job_update',
    'job_log',
    'chapter_update',
    'heartbeat',
  ];

  function connect(): void {
    if (closed) return;
    handlers.onStatus(attempt === 0 ? 'connecting' : 'reconnecting');
    source = new EventSource(url as string);

    source.onopen = () => {
      attempt = 0;
      handlers.onStatus('live');
    };

    for (const name of names) {
      source.addEventListener(name, (message) => {
        let data: Record<string, unknown> = {};
        try {
          data = JSON.parse((message as MessageEvent<string>).data) as Record<
            string,
            unknown
          >;
        } catch {
          return; // a malformed frame is dropped, never fatal
        }
        handlers.onEvent({ event: name, data });
      });
    }

    source.onerror = () => {
      if (closed) return;
      source?.close();
      source = null;
      attempt += 1;
      handlers.onStatus('reconnecting');
      timer = setTimeout(connect, nextReconnectDelay(attempt - 1));
    };
  }

  connect();

  return () => {
    closed = true;
    if (timer !== null) clearTimeout(timer);
    timer = null;
    source?.close();
    source = null;
  };
}
