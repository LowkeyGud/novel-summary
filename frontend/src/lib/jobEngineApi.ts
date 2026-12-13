/**
 * jobEngineApi — the durable-engine endpoints the Queue never called before.
 *
 * Why a separate module: these are additive endpoints (priority/reorder,
 * run-when-away, plan, units, error catalog, resume-interrupted) and the
 * existing `lib/api.ts` is already large. Same conventions as `api.ts`: the
 * bearer token comes from the shell bootstrap, non-2xx becomes an Error with
 * the sidecar's `detail` text.
 */

import type {
  AckResponse,
  ErrorCatalogResponse,
  Job,
  JobPlanResponse,
  JobWorkUnitsResponse,
  JobsResponse,
  ResumeInterruptedResponse,
} from '../../../contracts/entities';
import { getBootstrap } from './config';

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const bootstrap = getBootstrap();
  if (bootstrap === null) throw new Error('Sidecar not connected');
  const headers = new Headers(init.headers);
  headers.set('Authorization', `Bearer ${bootstrap.token}`);
  if (init.body !== undefined) headers.set('Content-Type', 'application/json');

  let response: Response;
  try {
    response = await fetch(`http://127.0.0.1:${bootstrap.port}/api${path}`, {
      ...init,
      headers,
    });
  } catch (cause) {
    throw new Error(cause instanceof Error ? cause.message : 'Network error', { cause });
  }

  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    const detail =
      payload !== null &&
      typeof payload === 'object' &&
      'detail' in payload &&
      typeof (payload as { detail?: unknown }).detail === 'string'
        ? (payload as { detail: string }).detail
        : `HTTP ${response.status}`;
    throw new Error(detail);
  }
  return payload as T;
}

/** Typed error table: code → message + ONE suggested fix. */
export function getErrorCatalog(): Promise<ErrorCatalogResponse> {
  return request<ErrorCatalogResponse>('/errors/catalog');
}

/** Resume every INTERRUPTED job at its exact stored phase/chapter. */
export function resumeInterruptedJobs(): Promise<ResumeInterruptedResponse> {
  return request<ResumeInterruptedResponse>('/jobs/resume-interrupted', { method: 'POST' });
}

/** Priority for one job; higher runs first. */
export function setJobPriority(jobId: number, priority: number): Promise<Job> {
  return request<Job>(`/jobs/${encodeURIComponent(String(jobId))}/priority`, {
    method: 'POST',
    body: JSON.stringify({ priority }),
  });
}

/** Queue order: the first id in `jobIds` runs next. */
export function reorderJobs(jobIds: number[]): Promise<JobsResponse> {
  return request<JobsResponse>('/jobs/reorder', {
    method: 'POST',
    body: JSON.stringify({ job_ids: jobIds }),
  });
}

/** Toggle a job's "run when I'm away" mode. */
export function setRunWhenAway(jobId: number, enabled: boolean): Promise<Job> {
  return request<Job>(`/jobs/${encodeURIComponent(String(jobId))}/run-when-away`, {
    method: 'POST',
    body: JSON.stringify({ enabled }),
  });
}

/** Quota-planner estimate: chapters/day and the estimated finish date. */
export function getJobPlan(jobId: number): Promise<JobPlanResponse> {
  return request<JobPlanResponse>(`/jobs/${encodeURIComponent(String(jobId))}/plan`);
}

/** Persisted per-chapter work units of a job. */
export function listJobUnits(jobId: number): Promise<JobWorkUnitsResponse> {
  return request<JobWorkUnitsResponse>(
    `/jobs/${encodeURIComponent(String(jobId))}/units`,
  );
}

/** Move a QUEUED job to the front of the queue. */
export async function moveJobToFront(jobId: number, queuedIds: number[]): Promise<JobsResponse> {
  const ordered = [jobId, ...queuedIds.filter((id) => id !== jobId)];
  return reorderJobs(ordered);
}

export function pauseJob(jobId: number): Promise<AckResponse> {
  return request<AckResponse>(`/jobs/${encodeURIComponent(String(jobId))}/pause`, {
    method: 'POST',
  });
}

export function resumeJob(jobId: number): Promise<AckResponse> {
  return request<AckResponse>(`/jobs/${encodeURIComponent(String(jobId))}/resume`, {
    method: 'POST',
  });
}

export function cancelJob(jobId: number): Promise<AckResponse> {
  return request<AckResponse>(`/jobs/${encodeURIComponent(String(jobId))}/cancel`, {
    method: 'POST',
  });
}
