/**
 * JobEnginePanel — the live, app-wide surface for durable jobs.
 *
 * It subscribes to the sidecar's SSE stream (no polling) and shows:
 *   - an "interrupted jobs" prompt after a crash/exit, with one resume action;
 *   - every active job with its persisted work-unit progress and ETA;
 *   - the paused job's typed reason plus its ONE suggested fix, taken from the
 *     error catalog rather than invented per view;
 *   - the queue controls the durable engine added: run-next (reorder),
 *     run-when-away, resume, pause and cancel.
 *
 * Desktop notifications are fired here too (job done, needs login, quota hit),
 * unless the Queue view is on screen — it already notifies for the same job.
 */

import { useEffect, useMemo, useReducer, useRef, useState } from 'react';
import type { ErrorInfo, JobPlanResponse, JobWithProgress } from '../../../contracts/entities';
import { useToast } from './Toast';
import {
  applyJobEvent,
  initialJobEngineState,
  type JobStreamStatus,
  subscribeJobEvents,
} from '../lib/jobEvents';
import * as engine from '../lib/jobEngineApi';
import { notifyJobTerminal } from '../lib/notifications';
import { formatTimestamp } from '../lib/format';
import { setActiveJobsInTray } from '../lib/tray';
import '../styles/job-engine.css';

interface JobEnginePanelProps {
  /** Called by "Open queue". */
  onOpenQueue: () => void;
  /** Fire desktop notifications here (false while the Queue view is open). */
  notify: boolean;
}

const ACTIVE_STATUSES = new Set(['QUEUED', 'SCRAPING', 'SUMMARIZING', 'EXPORTING']);
const RESUMABLE_STATUSES = new Set(['PAUSED', 'INTERRUPTED']);
const MAX_VISIBLE_JOBS = 3;

/** First token of an engine message ("login_required: …" → login_required). */
function pauseCode(errorMessage: string | null | undefined): string | null {
  if (!errorMessage) return null;
  const match = /^([a-zA-Z_]{3,40})\s*[:—]/.exec(errorMessage.trim());
  return match === null ? null : match[1];
}

/** "≈ 2 h 15 min left" / "finishes 14:32" from the planner estimate. */
export function formatEta(plan: JobPlanResponse | undefined): string | null {
  if (plan === undefined) return null;
  if (plan.chapters_remaining === 0) return 'nothing left to run';
  if (plan.estimated_seconds_remaining === null) return null;
  const seconds = plan.estimated_seconds_remaining;
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.max(1, Math.round((seconds % 3600) / 60));
  const left = hours > 0 ? `${hours} h ${minutes} min` : `${minutes} min`;
  const finish = plan.estimated_finish_at;
  if (finish === null) return `≈ ${left} left`;
  const date = new Date(finish);
  if (Number.isNaN(date.getTime())) return `≈ ${left} left`;
  return `≈ ${left} left · finishes ${date.toLocaleString()}`;
}

function statusLabel(job: JobWithProgress): string {
  if (job.status === 'PAUSED' || job.status === 'INTERRUPTED') {
    return job.status === 'INTERRUPTED' ? 'interrupted' : 'paused';
  }
  if (job.current_phase) return `${job.status.toLowerCase()} · ${job.current_phase.toLowerCase()}`;
  return job.status.toLowerCase();
}

function progressText(job: JobWithProgress): string | null {
  const total = job.units_total ?? 0;
  if (total === 0) return null;
  return `${job.units_done ?? 0}/${total} chapters`;
}

export function JobEnginePanel({ onOpenQueue, notify }: JobEnginePanelProps) {
  const { toast } = useToast();
  const [state, dispatch] = useReducer(applyJobEvent, initialJobEngineState);
  const [connection, setConnection] = useState<JobStreamStatus>('connecting');
  const [catalog, setCatalog] = useState<Map<string, ErrorInfo>>(new Map());
  const [plans, setPlans] = useState<Map<number, JobPlanResponse>>(new Map());
  const [dismissedInterrupted, setDismissedInterrupted] = useState(false);
  const [busyJobId, setBusyJobId] = useState<number | null>(null);
  const previousStatuses = useRef<Map<number, string> | null>(null);
  const plannedIds = useRef<Set<number>>(new Set());

  // --- live stream ------------------------------------------------------
  useEffect(() => {
    return subscribeJobEvents({
      onEvent: (event) => dispatch(event),
      onStatus: (status) => setConnection(status),
    });
  }, []);

  // --- typed error table (best effort, once) ----------------------------
  useEffect(() => {
    let cancelled = false;
    engine
      .getErrorCatalog()
      .then((res) => {
        if (cancelled) return;
        setCatalog(new Map(res.errors.map((row) => [row.code, row])));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const interrupted = useMemo(
    () => state.jobs.filter((job) => job.status === 'INTERRUPTED'),
    [state.jobs],
  );

  const visibleJobs = useMemo(
    () =>
      state.jobs
        .filter(
          (job) =>
            ACTIVE_STATUSES.has(job.status) ||
            RESUMABLE_STATUSES.has(job.status) ||
            job.run_when_away === true,
        )
        .slice(0, MAX_VISIBLE_JOBS),
    [state.jobs],
  );

  // --- sync active job presence with Tauri system tray -------------------
  useEffect(() => {
    const hasActive = state.jobs.some((job) => ACTIVE_STATUSES.has(job.status));
    void setActiveJobsInTray(hasActive);
  }, [state.jobs]);

  // --- planner estimates for active jobs --------------------------------
  useEffect(() => {
    for (const job of state.jobs) {
      if (!ACTIVE_STATUSES.has(job.status)) continue;
      if (plannedIds.current.has(job.id)) continue;
      plannedIds.current.add(job.id);
      engine
        .getJobPlan(job.id)
        .then((plan) => setPlans((prev) => new Map(prev).set(job.id, plan)))
        .catch(() => undefined);
    }
  }, [state.jobs]);

  // --- desktop notifications on status transitions ----------------------
  useEffect(() => {
    const previous = previousStatuses.current;
    const next = new Map<number, string>();
    for (const job of state.jobs) {
      next.set(job.id, job.status);
      if (!notify || previous === null) continue;
      if (previous.get(job.id) === job.status) continue;
      if (job.status === 'DONE' || job.status === 'FAILED') {
        void notifyJobTerminal(job.status, job).catch(() => undefined);
      } else if (job.status === 'PAUSED' && job.error_message) {
        void notifyJobTerminal('PAUSED', job).catch(() => undefined);
      }
    }
    previousStatuses.current = next;
  }, [state.jobs, notify]);

  const queuedIds = useMemo(
    () => state.jobs.filter((job) => job.status === 'QUEUED').map((job) => job.id),
    [state.jobs],
  );

  async function runAction(job: JobWithProgress, action: () => Promise<unknown>, done: string) {
    setBusyJobId(job.id);
    try {
      await action();
      toast({ variant: 'success', title: done });
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Job action failed',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusyJobId(null);
    }
  }

  async function resumeInterrupted() {
    try {
      const res = await engine.resumeInterruptedJobs();
      toast({
        variant: 'success',
        title: res.detail,
        description: res.skipped.length > 0 ? `Not resumed: ${res.skipped.join(', ')}` : undefined,
      });
      setDismissedInterrupted(true);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not resume interrupted jobs',
        description: err instanceof Error ? err.message : String(err),
      });
    }
  }

  const latestProblem = useMemo(() => {
    for (const job of visibleJobs) {
      if (!RESUMABLE_STATUSES.has(job.status)) continue;
      const logs = state.logs.get(job.id) ?? [];
      const problem = logs.find((log) => log.level === 'warn' || log.level === 'error');
      if (problem) return { job, log: problem };
    }
    return null;
  }, [visibleJobs, state.logs]);

  if (connection === 'offline' || state.jobs.length === 0) return null;

  const problemCode = latestProblem ? pauseCode(latestProblem.job.error_message) : null;
  const problemSpec = problemCode !== null ? catalog.get(problemCode) : undefined;

  return (
    <section className="job-engine" aria-label="Job engine">
      <header className="job-engine__header">
        <span className="job-engine__title">Job engine</span>
        <span
          className={`job-engine__link job-engine__link--${connection}`}
          title={connection === 'live' ? 'Live event stream connected' : 'Reconnecting to the sidecar'}
        >
          {connection === 'live' ? '● live' : '○ reconnecting'}
        </span>
        <button type="button" className="job-engine__link" onClick={onOpenQueue}>
          Open queue
        </button>
      </header>

      {interrupted.length > 0 && !dismissedInterrupted && (
        <div className="job-engine__banner" role="status">
          <div>
            <strong>
              {interrupted.length} job{interrupted.length === 1 ? '' : 's'} interrupted
            </strong>
            <p className="job-engine__muted">
              The app stopped while these jobs were running. Resume continues at the exact
              chapter — finished chapters are never summarized twice.
            </p>
          </div>
          <div className="job-engine__actions">
            <button
              type="button"
              className="job-engine__button job-engine__button--primary"
              onClick={() => void resumeInterrupted()}
            >
              Resume interrupted jobs
            </button>
            <button
              type="button"
              className="job-engine__button"
              onClick={() => setDismissedInterrupted(true)}
            >
              Later
            </button>
          </div>
        </div>
      )}

      <ul className="job-engine__jobs">
        {visibleJobs.map((job) => {
          const code = pauseCode(job.error_message);
          const spec = code !== null ? catalog.get(code) : undefined;
          const units = state.units;
          const currentUnit =
            job.current_chapter_index === null || job.current_chapter_index === undefined
              ? null
              : units.get(`${job.id}:${job.current_chapter_index}`) ?? null;
          const progress = progressText(job);
          const eta = ACTIVE_STATUSES.has(job.status) ? formatEta(plans.get(job.id)) : null;
          const busy = busyJobId === job.id;
          return (
            <li key={job.id} className="job-engine__job">
              <div className="job-engine__job-main">
                <span className="job-engine__job-title">
                  #{job.id} {job.novel_title ?? 'Unknown novel'}
                </span>
                <span className={`job-engine__badge job-engine__badge--${job.status.toLowerCase()}`}>
                  {statusLabel(job)}
                </span>
                {progress !== null && <span className="job-engine__muted">{progress}</span>}
                {currentUnit !== null && (
                  <span className="job-engine__muted">
                    chapter {currentUnit.chapter_index} · {currentUnit.state}
                  </span>
                )}
                {eta !== null && <span className="job-engine__muted">{eta}</span>}
                {job.run_when_away === true && (
                  <span className="job-engine__badge job-engine__badge--away">away mode</span>
                )}
              </div>

              {(spec !== undefined || job.error_message) && RESUMABLE_STATUSES.has(job.status) && (
                <p className="job-engine__reason">
                  <strong>{spec?.title ?? 'Needs attention'}:</strong>{' '}
                  {spec?.message ?? job.error_message}
                  {spec !== undefined && (
                    <span className="job-engine__fix"> Fix: {spec.suggested_fix}</span>
                  )}
                </p>
              )}

              <div className="job-engine__actions">
                {ACTIVE_STATUSES.has(job.status) && (
                  <button
                    type="button"
                    className="job-engine__button"
                    disabled={busy}
                    onClick={() => void runAction(job, () => engine.pauseJob(job.id), `Job #${job.id} paused`)}
                  >
                    Pause
                  </button>
                )}
                {RESUMABLE_STATUSES.has(job.status) && (
                  <button
                    type="button"
                    className="job-engine__button job-engine__button--primary"
                    disabled={busy}
                    onClick={() => void runAction(job, () => engine.resumeJob(job.id), `Job #${job.id} resumed`)}
                  >
                    Resume
                  </button>
                )}
                {job.status !== 'DONE' && job.status !== 'FAILED' && job.status !== 'CANCELLED' && (
                  <button
                    type="button"
                    className="job-engine__button"
                    disabled={busy}
                    onClick={() => void runAction(job, () => engine.cancelJob(job.id), `Job #${job.id} cancelled`)}
                  >
                    Cancel
                  </button>
                )}
                {job.status === 'QUEUED' && (
                  <button
                    type="button"
                    className="job-engine__button"
                    disabled={busy}
                    onClick={() =>
                      void runAction(
                        job,
                        () => engine.moveJobToFront(job.id, queuedIds),
                        `Job #${job.id} will run next`,
                      )
                    }
                  >
                    Run next
                  </button>
                )}
                {job.status !== 'DONE' && job.status !== 'CANCELLED' && (
                  <button
                    type="button"
                    className={`job-engine__button${job.run_when_away === true ? ' job-engine__button--active' : ''}`}
                    disabled={busy}
                    aria-pressed={job.run_when_away === true}
                    onClick={() =>
                      void runAction(
                        job,
                        () => engine.setRunWhenAway(job.id, job.run_when_away !== true),
                        job.run_when_away === true
                          ? `Job #${job.id} will fail fast again`
                          : `Job #${job.id} will wait for you`,
                      )
                    }
                  >
                    Run when away: {job.run_when_away === true ? 'on' : 'off'}
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ul>

      {latestProblem !== null && (
        <p className="job-engine__muted job-engine__log">
          <span>{formatTimestamp(problemAt(latestProblem.log.created_at))}</span>{' '}
          {latestProblem.log.message}
          {problemSpec !== undefined && <> — {problemSpec.suggested_fix}</>}
        </p>
      )}
    </section>
  );
}

/** `formatTimestamp` wants an ISO-ish string; SQLite writes "YYYY-MM-DD HH:MM:SS". */
function problemAt(createdAt: string): string {
  return createdAt.includes('T') ? createdAt : createdAt.replace(' ', 'T') + 'Z';
}
