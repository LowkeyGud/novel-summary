import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type {
  AutomationStep,
  ExportFile,
  JobLog,
  JobStatus,
  JobWithProgress,
} from '../../../contracts/entities';
import { apiErrorMessage } from '../lib/api';
import * as dataService from '../lib/dataService';
import { formatTimestamp } from '../lib/format';
import { jobProgress } from '../lib/jobProgress';
import { notifyJobTerminal } from '../lib/notifications';
import { EpubReader } from '../components/EpubReader';
import { AttentionCard, groupAttentionJobs } from '../components/AttentionCard';
import { ExportDialog } from '../components/ExportDialog';
import { Badge } from '../components/Badge';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { EmptyState } from '../components/EmptyState';
import { ErrorState } from '../components/ErrorState';
import { LoadingSkeleton } from '../components/LoadingSkeleton';
import { PageHeader } from '../components/PageHeader';
import { ProgressBar } from '../components/ProgressBar';
import { Tooltip } from '../components/Tooltip';
import { useToast } from '../components/Toast';
import {
  FileTextIcon,
  FolderOpenIcon,
  PauseIcon,
  PlayIcon,
  RefreshIcon,
  XIcon,
} from '../components/icons';

type ControlAction = 'pause' | 'resume' | 'cancel' | 'retry';
type QueueAction = ControlAction | 'export';

const TERMINAL_STATUSES: ReadonlySet<JobStatus> = new Set(['DONE', 'FAILED', 'CANCELLED']);
/** Statuses that keep the 2 s poll running. */
const ACTIVE_STATUSES: ReadonlySet<JobStatus> = new Set([
  'QUEUED',
  'SCRAPING',
  'SUMMARIZING',
  'EXPORTING',
  'PAUSED',
  'NEEDS_ATTENTION',
]);

/** Statuses that occupy the global summarizer semaphore (the scrape phase too). */
const SUMMARIZING_STATUSES: ReadonlySet<JobStatus> = new Set(['SCRAPING', 'SUMMARIZING', 'EXPORTING']);

/** Fixed render order: Active → Paused → Finished. */
interface QueueSection {
  id: 'active' | 'paused' | 'finished';
  title: string;
  statuses: ReadonlySet<JobStatus>;
}

const QUEUE_SECTIONS: readonly QueueSection[] = [
  {
    id: 'active',
    title: 'Active',
    statuses: new Set<JobStatus>(['QUEUED', 'SCRAPING', 'SUMMARIZING', 'EXPORTING']),
  },
  { id: 'paused', title: 'Paused', statuses: new Set<JobStatus>(['PAUSED', 'NEEDS_ATTENTION']) },
  { id: 'finished', title: 'Finished', statuses: new Set<JobStatus>(['DONE', 'FAILED', 'CANCELLED']) },
];

const POLL_INTERVAL_MS = 2000;

/** 48 px tolerance when deciding whether the log drawer is pinned to the bottom. */
const LOGS_BOTTOM_TOLERANCE_PX = 48;

const CONTROL_HANDLERS: Record<ControlAction, (id: number) => Promise<{ ok: boolean; detail: string }>> = {
  pause: dataService.pauseJob,
  resume: dataService.resumeJob,
  cancel: dataService.cancelJob,
  retry: dataService.retryFailed,
};

const ACTION_LABELS: Record<ControlAction, string> = {
  pause: 'Pause job',
  resume: 'Resume job',
  cancel: 'Cancel job',
  retry: 'Retry failed chapters',
};

const ACTION_PAST_TENSE: Record<ControlAction, string> = {
  pause: 'paused',
  resume: 'resumed',
  cancel: 'cancelled',
  retry: 'retry started',
};

function ControlIcon({ action }: { action: ControlAction }) {
  switch (action) {
    case 'pause':
      return <PauseIcon size={13} />;
    case 'resume':
      return <PlayIcon size={13} />;
    case 'cancel':
      return <XIcon size={13} />;
    case 'retry':
      return <RefreshIcon size={13} />;
  }
}

/**
 * Row action enablement per the job state machine contract. FAILED retries
 * render as an explicit labeled "Retry failed" button (Phase 2-B) — the icon
 * slot would duplicate it, so 'retry' is no longer part of this list.
 */
function actionsForJob(job: JobWithProgress): QueueAction[] {
  const actions: QueueAction[] = [];
  const nonTerminal = !TERMINAL_STATUSES.has(job.status);
  if (nonTerminal && job.status !== 'PAUSED') actions.push('pause');
  if (job.status === 'PAUSED') actions.push('resume');
  if (nonTerminal) actions.push('cancel');
  actions.push('export');
  return actions;
}

/**
 * Notifications hook (Phase 2-B): diff the previous jobs snapshot by id and
 * fire a desktop notification when a job TRANSITIONS into DONE or FAILED, or
 * into PAUSED with a pause reason (the frozen Job contract has no dedicated
 * pause_reason field, so error_message doubles as one). The very first
 * snapshot never fires — pre-existing states must stay silent. Transitions
 * out of PAUSED intentionally do not notify. Returns the snapshot Map to
 * store for the next diff; never throws (notifyJobTerminal is best-effort).
 */
function notifyStatusTransitions(
  prev: Map<number, JobStatus> | null,
  jobs: JobWithProgress[],
): Map<number, JobStatus> {
  const next = new Map<number, JobStatus>();
  for (const job of jobs) {
    next.set(job.id, job.status);
    if (prev === null) continue; // first snapshot — never notify
    if (prev.get(job.id) === job.status) continue;
    if (job.status === 'DONE' || job.status === 'FAILED') {
      void notifyJobTerminal(job.status, job).catch(() => undefined);
    } else if (job.status === 'PAUSED' && job.error_message !== null) {
      void notifyJobTerminal('PAUSED', job).catch(() => undefined);
    }
  }
  return next;
}

/**
 * Job queue, live from GET /api/jobs. Polls every 2 s while any job is
 * non-terminal (snapshot stays visible between ticks), stops otherwise, and
 * restarts after control actions or a manual refresh. Row actions call the
 * control endpoints; failures surface as toasts with the server detail.
 * The log drawer fetches GET /api/jobs/{id} (logs newest-first → rendered
 * oldest-first) and refreshes on every poll tick while open, auto-scrolling
 * while the user is pinned to the bottom.
 *
 * Phase 2-B: rows are grouped into Active / Paused / Finished sections, a
 * concurrency badge reflects the global summarizer semaphore, each row can
 * expand an export-history panel (listExports, refreshed on the same cycle
 * as listJobs) with Download + Read (EPUB) actions, FAILED jobs get a
 * labeled retry button, and terminal/paused transitions fire desktop
 * notifications (lib/notifications.ts).
 */
export function QueueView() {
  const { toast } = useToast();
  const [jobs, setJobs] = useState<JobWithProgress[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);

  // ------------------------------------------------------------------
  // Export history per job (Phase 2-B) + EPUB reader state
  // ------------------------------------------------------------------

  const [exportsByJob, setExportsByJob] = useState<Map<number, ExportFile[]>>(new Map());
  const exportsInFlightRef = useRef(false);
  const [expandedJobId, setExpandedJobId] = useState<number | null>(null);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);
  const [readerExport, setReaderExport] = useState<ExportFile | null>(null);
  const [clearingFinished, setClearingFinished] = useState(false);

  const fetchExports = useCallback(async () => {
    if (exportsInFlightRef.current) return; // guard against overlapping requests
    exportsInFlightRef.current = true;
    try {
      const res = await dataService.listExports();
      const map = new Map<number, ExportFile[]>();
      for (const exp of res.exports) {
        const list = map.get(exp.job_id);
        if (list !== undefined) list.push(exp);
        else map.set(exp.job_id, [exp]);
      }
      setExportsByJob(map);
    } catch {
      // Export history is auxiliary — keep the last snapshot on failure.
    } finally {
      exportsInFlightRef.current = false;
    }
  }, []);

  // ------------------------------------------------------------------
  // Jobs refresh + polling
  // ------------------------------------------------------------------

  const [falseAlarmPattern, setFalseAlarmPattern] = useState<Record<number, string>>({});
  const [falseAlarmBusy, setFalseAlarmBusy] = useState<number | null>(null);
  const inFlightRef = useRef(false);
  const hasDataRef = useRef(false);
  const prevStatusesRef = useRef<Map<number, JobStatus> | null>(null);

  const refresh = useCallback(async () => {
    if (inFlightRef.current) return; // guard against overlapping requests
    inFlightRef.current = true;
    void fetchExports(); // same refresh cycle; fails independently, never blocks jobs
    try {
      const res = await dataService.listJobs();
      hasDataRef.current = true;
      setJobs(res.jobs);
      setError(null);
      setPollError(null);
      prevStatusesRef.current = notifyStatusTransitions(prevStatusesRef.current, res.jobs);
    } catch (err: unknown) {
      const message = apiErrorMessage(err);
      if (!hasDataRef.current) {
        setError(message); // initial load failure
      } else {
        setPollError(message); // keep the last successful snapshot
      }
    } finally {
      inFlightRef.current = false;
    }
  }, [fetchExports]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const hasActive = jobs !== null && jobs.some((job) => ACTIVE_STATUSES.has(job.status));

  // ------------------------------------------------------------------
  // Logs drawer state
  // ------------------------------------------------------------------

  const [logsJob, setLogsJob] = useState<JobWithProgress | null>(null);
  const [logs, setLogs] = useState<JobLog[] | null>(null);
  const [steps, setSteps] = useState<AutomationStep[] | null>(null);
  const [logsLoading, setLogsLoading] = useState(false);
  const [logsError, setLogsError] = useState<string | null>(null);
  const logsJobIdRef = useRef<number | null>(null);

  // Auto-scroll: remember whether the drawer is pinned to the bottom BEFORE
  // new logs replace the list; after the update, follow the newest entries
  // only when the user had not scrolled up (logs render oldest-first, so new
  // entries append at the end).
  const logsScrollRef = useRef<HTMLDivElement | null>(null);
  const logsAtBottomRef = useRef(true);
  const logsHasContentRef = useRef(false);
  const [logsAtBottom, setLogsAtBottom] = useState(true);

  function logsWereAtBottom(): boolean {
    if (!logsHasContentRef.current) return true; // first fill (skeleton) — start pinned
    const el = logsScrollRef.current;
    if (el === null) return true;
    return el.scrollTop + el.clientHeight >= el.scrollHeight - LOGS_BOTTOM_TOLERANCE_PX;
  }

  function handleLogsScroll() {
    const atBottom = logsWereAtBottom();
    logsAtBottomRef.current = atBottom;
    setLogsAtBottom((prev) => (prev === atBottom ? prev : atBottom));
  }

  function jumpToLatestLogs() {
    const el = logsScrollRef.current;
    if (el !== null) el.scrollTop = el.scrollHeight;
    logsAtBottomRef.current = true;
    setLogsAtBottom(true);
  }

  // After the logs state updates: append-follow when pinned to the bottom,
  // otherwise leave scrollTop untouched (unchanged old entries keep the
  // scroll position meaningful).
  useEffect(() => {
    if (logs === null) return;
    if (!logsAtBottomRef.current) return;
    const el = logsScrollRef.current;
    if (el !== null) el.scrollTop = el.scrollHeight;
  }, [logs]);

  const fetchLogs = useCallback(async (jobId: number) => {
    try {
      const [res, stepsRes] = await Promise.all([
        dataService.getJob(jobId),
        dataService.getJobSteps(jobId, 20).catch(() => null),
      ]);
      if (logsJobIdRef.current !== jobId) return; // drawer switched/closed
      logsAtBottomRef.current = logsWereAtBottom();
      logsHasContentRef.current = true;
      setLogs(res.logs.slice().reverse()); // API is newest-first → render oldest-first
      if (stepsRes !== null) setSteps(stepsRes.steps);
      setLogsJob((prev) => (prev && prev.id === res.job.id ? { ...prev, ...res.job } : prev));
      setLogsError(null);
    } catch (err: unknown) {
      if (logsJobIdRef.current !== jobId) return;
      setLogsError(apiErrorMessage(err));
    }
  }, []);

  async function handleFalseAlarm(job: JobWithProgress, defaultPattern: string) {
    const pattern = (falseAlarmPattern[job.id] ?? defaultPattern).trim();
    if (!pattern || falseAlarmBusy === job.id) return;
    setFalseAlarmBusy(job.id);
    try {
      const res = await dataService.summarizerFalseAlarm({ pattern, job_id: job.id });
      toast({
        variant: 'success',
        title: `Ignored "${res.ignored_pattern}"`,
        description: res.detail,
      });
      await refresh();
    } catch (err) {
      toast({
        variant: 'error',
        title: 'Could not ignore pattern',
        description: apiErrorMessage(err),
      });
    } finally {
      setFalseAlarmBusy(null);
    }
  }

  function handleViewLogs(job: JobWithProgress) {
    logsJobIdRef.current = job.id;
    setLogsJob(job);
    setLogs(null);
    setSteps(null);
    setLogsError(null);
    setLogsLoading(true);
    logsAtBottomRef.current = true; // a fresh drawer starts pinned to the bottom
    logsHasContentRef.current = false;
    setLogsAtBottom(true);
    Promise.all([
      dataService.getJob(job.id),
      dataService.getJobSteps(job.id, 20).catch(() => null),
    ])
      .then(([res, stepsRes]) => {
        if (logsJobIdRef.current !== job.id) return;
        logsAtBottomRef.current = logsWereAtBottom();
        logsHasContentRef.current = true;
        setLogs(res.logs.slice().reverse());
        if (stepsRes !== null) setSteps(stepsRes.steps);
        setLogsJob((prev) => (prev && prev.id === res.job.id ? { ...prev, ...res.job } : prev));
      })
      .catch((err: unknown) => {
        if (logsJobIdRef.current !== job.id) return;
        setLogsError(apiErrorMessage(err));
      })
      .finally(() => {
        if (logsJobIdRef.current === job.id) setLogsLoading(false);
      });
  }

  // Poll the jobs list every 2 s while anything is non-terminal, refreshing
  // the open log drawer on the same tick. Declared after fetchLogs so the
  // dependency list can reference it.
  useEffect(() => {
    if (!hasActive) return;
    const timer = window.setInterval(() => {
      void refresh();
      const openId = logsJobIdRef.current;
      if (openId !== null) void fetchLogs(openId);
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [hasActive, refresh, fetchLogs]);

  function closeLogs() {
    logsJobIdRef.current = null;
    setLogsJob(null);
    setLogs(null);
    setSteps(null);
    setLogsError(null);
    logsAtBottomRef.current = true;
    logsHasContentRef.current = false;
    setLogsAtBottom(true);
  }

  // ------------------------------------------------------------------
  // Export dialog state
  // ------------------------------------------------------------------

  const [exportJob, setExportJob] = useState<JobWithProgress | null>(null);

  // ------------------------------------------------------------------
  // Row actions
  // ------------------------------------------------------------------

  async function handleControlAction(job: JobWithProgress, action: ControlAction) {
    try {
      const ack = await CONTROL_HANDLERS[action](job.id);
      toast({
        variant: 'success',
        title: `Job #${job.id} ${ACTION_PAST_TENSE[action]}`,
        description: ack.detail,
      });
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: `Could not ${ACTION_LABELS[action].toLowerCase()} (job #${job.id})`,
        description: apiErrorMessage(err),
      });
    } finally {
      void refresh(); // restart polling / update enablement
    }
  }

  /** Download an export artifact through the authenticated endpoint. */
  async function handleDownload(exp: ExportFile) {
    setDownloadingId(exp.id);
    try {
      const blob = await dataService.fetchExportFile(exp.id);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = exp.file_name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      // Revoke after a beat — revoking synchronously can abort larger
      // downloads before the browser has flushed the blob to disk.
      window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
      toast({
        variant: 'success',
        title: `Downloaded ${exp.file_name}`,
        description: `Saved to your Downloads folder (${(blob.size / 1024).toFixed(0)} KB).`,
      });
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: `Could not download ${exp.file_name}`,
        description: apiErrorMessage(err),
      });
    } finally {
      setDownloadingId(null);
    }
  }

  // ------------------------------------------------------------------
  // Render helpers
  // ------------------------------------------------------------------

  function renderJobRow(job: JobWithProgress): ReactNode {
    const progress = jobProgress(job);
    const jobExports = exportsByJob.get(job.id) ?? [];
    const exportsCount = jobExports.length;
    const expanded = expandedJobId === job.id && exportsCount > 0;
    const allMissing = expanded && jobExports.every((exp) => !exp.exists);
    return (
      <Fragment key={job.id}>
        <tr>
          <td className="table__num">#{job.id}</td>
          <td className="table__title" title={job.novel_title ?? undefined}>
            {job.novel_title ?? '—'}
          </td>
          <td className="table__num">
            {job.start_chapter_index}–{job.end_chapter_index}
          </td>
          <td className="table__mode">{job.output_mode}</td>
          <td className="table__progress-cell">
            <ProgressBar done={progress.done} total={progress.total} label={progress.label} />
          </td>
          <td>
            <Badge status={job.status} />
          </td>
          <td className="table__updated">{formatTimestamp(job.updated_at)}</td>
          <td>
            <div className="table__actions">
              {exportsCount > 0 && (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-expanded={expanded}
                  aria-label={`${exportsCount} ${exportsCount === 1 ? 'export' : 'exports'} — toggle export history`}
                  onClick={() =>
                    setExpandedJobId((current) => (current === job.id ? null : job.id))
                  }
                >
                  {exportsCount} {exportsCount === 1 ? 'export' : 'exports'}
                </Button>
              )}
              {job.status === 'FAILED' && (
                <Tooltip label={ACTION_LABELS.retry}>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => void handleControlAction(job, 'retry')}
                  >
                    <RefreshIcon size={13} />
                    Retry failed
                  </Button>
                </Tooltip>
              )}
              {actionsForJob(job).map((action) =>
                action === 'export' ? (
                  <Tooltip key={action} label="Export this job's output">
                    <Button
                      size="sm"
                      variant="secondary"
                      aria-label={`Export job ${job.id}`}
                      onClick={() => setExportJob(job)}
                    >
                      Export
                    </Button>
                  </Tooltip>
                ) : (
                  <Tooltip key={action} label={ACTION_LABELS[action]}>
                    <Button
                      size="sm"
                      variant={action === 'cancel' ? 'danger' : 'ghost'}
                      className="btn--icon"
                      aria-label={`${ACTION_LABELS[action]} (job ${job.id})`}
                      onClick={() => void handleControlAction(job, action)}
                    >
                      <ControlIcon action={action} />
                    </Button>
                  </Tooltip>
                ),
              )}
              <Tooltip label="View job logs">
                <Button
                  size="sm"
                  variant="ghost"
                  className="btn--icon"
                  aria-label={`View logs for job ${job.id}`}
                  onClick={() => handleViewLogs(job)}
                >
                  <FileTextIcon size={13} />
                </Button>
              </Tooltip>
            </div>
          </td>
        </tr>
        {job.status === 'PAUSED' && job.error_message && job.error_message.includes('matched:') && (() => {
          const matched = job.error_message.match(/'([^']+)'/)?.[1] ?? '';
          const val = falseAlarmPattern[job.id] ?? matched;
          return (
            <tr className="queue-false-alarm__row">
              <td colSpan={8}>
                <div className="queue-false-alarm" style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', padding: '6px 0' }}>
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
                    False quota alarm? Pattern:
                  </span>
                  <input
                    type="text"
                    className="field__input"
                    aria-label={`False alarm pattern for job ${job.id}`}
                    value={val}
                    onChange={(e) => setFalseAlarmPattern((prev) => ({ ...prev, [job.id]: e.target.value }))}
                    style={{ width: 180, padding: '4px 8px', fontSize: 'var(--text-xs)' }}
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={falseAlarmBusy === job.id || !val.trim()}
                    onClick={() => void handleFalseAlarm(job, matched)}
                  >
                    {falseAlarmBusy === job.id ? 'Resuming…' : 'This was a false alarm — ignore pattern and resume'}
                  </Button>
                </div>
              </td>
            </tr>
          );
        })()}
        {expanded && (
          <tr className="queue-exports__row">
            <td colSpan={8}>
              <div className="queue-exports">
                {allMissing && (
                  <p className="queue-exports__hint" role="status">
                    File missing on disk — re-export this job to regenerate the artifact.
                  </p>
                )}
                <ul className="queue-exports__list">
                  {jobExports.map((exp) => (
                    <li key={exp.id} className="queue-exports__item" title={exp.file_path}>
                      <div className="queue-exports__meta">
                        <Badge status={exp.format} />
                        <span className="queue-exports__mode">{exp.content_mode}</span>
                        <span className="queue-exports__time">{formatTimestamp(exp.created_at)}</span>
                        {!exp.exists && (
                          <span className="queue-exports__missing" role="status">
                            File missing on disk
                          </span>
                        )}
                      </div>
                      <div className="queue-exports__actions">
                        <Tooltip
                          label={
                            exp.exists
                              ? `Download ${exp.file_name}`
                              : 'File missing on disk — re-export this job'
                          }
                        >
                          <Button
                            size="sm"
                            variant="secondary"
                            disabled={!exp.exists || downloadingId === exp.id}
                            aria-label={`Download ${exp.file_name}`}
                            onClick={() => void handleDownload(exp)}
                          >
                            {downloadingId === exp.id ? 'Downloading…' : 'Download'}
                          </Button>
                        </Tooltip>
                        {exp.format === 'EPUB' && (
                          <Tooltip
                            label={exp.exists ? 'Open in the EPUB reader' : 'File missing on disk'}
                          >
                            <Button
                              size="sm"
                              variant="ghost"
                              disabled={!exp.exists}
                              aria-label={`Read ${exp.file_name} in the EPUB reader`}
                              onClick={() => setReaderExport(exp)}
                            >
                              Read
                            </Button>
                          </Tooltip>
                        )}
                        <Tooltip
                          label={exp.exists ? 'Reveal the file in Explorer' : 'File missing on disk'}
                        >
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={!exp.exists}
                            aria-label={`Open folder containing ${exp.file_name}`}
                            onClick={() =>
                              void dataService.openPath(exp.file_path).catch((err: unknown) =>
                                toast({
                                  variant: 'error',
                                  title: 'Could not open the folder',
                                  description: apiErrorMessage(err),
                                }),
                              )
                            }
                          >
                            <FolderOpenIcon size={13} />
                            Folder
                          </Button>
                        </Tooltip>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            </td>
          </tr>
        )}
      </Fragment>
    );
  }

  const summarizingCount = jobs?.filter((job) => SUMMARIZING_STATUSES.has(job.status)).length ?? 0;
  const queuedCount = jobs?.filter((job) => job.status === 'QUEUED').length ?? 0;

  return (
    <div className="page page--queue">
      <PageHeader
        title="Queue"
        subtitle="Active and past scraping and summarization jobs."
        secondaryActions={
          <div className="page-head__actions">
            {(summarizingCount > 0 || queuedCount > 0) && (
              <Tooltip label="Parallel summarizer lanes process chapters concurrently">
                <span className="queue__concurrency">
                  {summarizingCount > 0 && (
                    <span className="badge badge--primary">
                      {summarizingCount === 1
                        ? '1 lane active'
                        : `${summarizingCount} lanes active`}
                    </span>
                  )}
                  {queuedCount > 0 && (
                    <span className="badge badge--muted">{queuedCount} queued</span>
                  )}
                </span>
              </Tooltip>
            )}
            <Button variant="secondary" size="sm" onClick={() => void refresh()}>
              <RefreshIcon size={14} />
              Refresh
            </Button>
          </div>
        }
      />

      {jobs !== null && jobs.length > 0 && (summarizingCount > 0 || queuedCount > 0) && (
        <section className="job-engine-panel card" aria-label="Engine status">
          <div className="job-engine-panel__stat">
            <span className="job-engine-panel__label">Running lanes</span>
            <strong className="job-engine-panel__value">{summarizingCount}</strong>
          </div>
          <div className="job-engine-panel__stat">
            <span className="job-engine-panel__label">Queued</span>
            <strong className="job-engine-panel__value">{queuedCount}</strong>
          </div>
          <div className="job-engine-panel__stat">
            <span className="job-engine-panel__label">Throughput</span>
            <strong className="job-engine-panel__value">
              {summarizingCount > 0 ? `~${summarizingCount * 2} ch/min` : '—'}
            </strong>
          </div>
          <div className="job-engine-panel__stat">
            <span className="job-engine-panel__label">ETA</span>
            <strong className="job-engine-panel__value">
              {summarizingCount > 0 ? 'Calculating…' : 'Idle'}
            </strong>
          </div>
        </section>
      )}

      {pollError !== null && (
        <p className="queue__poll-note" role="status">
          Live refresh failed: {pollError} — showing the last snapshot.
        </p>
      )}

      {error !== null && jobs === null ? (
        <ErrorState message={error} onRetry={() => void refresh()} />
      ) : jobs === null ? (
        <LoadingSkeleton variant="table" lines={6} />
      ) : jobs.length === 0 ? (
        <EmptyState
          title="No jobs in the queue"
          hint="Create a job from a novel's page to start scraping and summarizing."
        />
      ) : (
        <div className="queue__sections">
          {groupAttentionJobs(jobs).map((group) => (
            <AttentionCard
              key={group.key}
              group={group}
            />
          ))}
          {QUEUE_SECTIONS.map((section) => {
            const sectionJobs = jobs.filter((job) => section.statuses.has(job.status));
            if (sectionJobs.length === 0) return null; // empty sections stay hidden
            return (
              <section key={section.id} className="queue__section">
                <div className="queue__section-header">
                  <h2 className="queue__section-title">
                    {section.title}
                    <span className="queue__section-count">{sectionJobs.length}</span>
                  </h2>
                  {section.id === 'finished' && (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={clearingFinished}
                      onClick={() => {
                        setClearingFinished(true);
                        void dataService
                          .clearFinishedJobs()
                          .then((ack) => {
                            toast({ variant: 'success', title: ack.detail || 'Finished jobs cleared' });
                            return refresh();
                          })
                          .catch((err) => {
                            toast({ variant: 'error', title: `Clear failed: ${apiErrorMessage(err)}` });
                          })
                          .finally(() => setClearingFinished(false));
                      }}
                    >
                      {clearingFinished ? 'Clearing…' : 'Clear finished'}
                    </Button>
                  )}
                </div>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th scope="col">ID</th>
                        <th scope="col">Novel</th>
                        <th scope="col">Range</th>
                        <th scope="col">Mode</th>
                        <th scope="col">Progress</th>
                        <th scope="col">Status</th>
                        <th scope="col">Updated</th>
                        <th scope="col" style={{ textAlign: 'right' }}>
                          Actions
                        </th>
                      </tr>
                    </thead>
                    <tbody>{sectionJobs.map((job) => renderJobRow(job))}</tbody>
                  </table>
                </div>
              </section>
            );
          })}
        </div>
      )}

      <Dialog
        open={logsJob !== null}
        onOpenChange={(open) => {
          if (!open) closeLogs();
        }}
        variant="right"
        title={logsJob ? `Logs — job #${logsJob.id}` : 'Logs'}
        description={
          logsJob
            ? `${logsJob.novel_title ?? 'Unknown novel'} · chapters ${logsJob.start_chapter_index}–${logsJob.end_chapter_index}`
            : undefined
        }
      >
        {steps !== null && steps.length > 0 && (
          <section className="timeline" aria-label="Last 20 automation steps">
            <h3 className="timeline__title">Last {steps.length} automation steps</h3>
            <ol className="timeline__list">
              {steps.map((s) => (
                <li key={s.id} className={`timeline__item timeline__item--${s.status}`}>
                  <div className="timeline__head">
                    <span className="timeline__step">{s.step}</span>
                    <span className="timeline__meta">
                      {s.chapter_index !== null && <span>ch. {s.chapter_index}</span>}
                      {s.provider_id && <span>{s.provider_id}</span>}
                      {typeof s.duration_ms === 'number' && <span>{s.duration_ms} ms</span>}
                      <span className={`badge badge--${s.status === 'fail' ? 'danger' : s.status === 'warn' ? 'warning' : 'success'}`}>
                        {s.status}
                      </span>
                    </span>
                  </div>
                  {s.detail && <p className="timeline__detail">{s.detail}</p>}
                  {s.screenshot_path && (
                    <code className="timeline__shot" title={s.screenshot_path}>
                      Screenshot: {s.screenshot_path}
                    </code>
                  )}
                </li>
              ))}
            </ol>
          </section>
        )}
        {logs !== null && !logsAtBottom && (
          <div className="queue__logs-actions">
            <Button variant="ghost" size="sm" onClick={jumpToLatestLogs}>
              Auto-scroll paused — jump to latest
            </Button>
          </div>
        )}
        <div className="logs logs--mono" ref={logsScrollRef} onScroll={handleLogsScroll}>
          {logsLoading && <LoadingSkeleton variant="lines" lines={8} />}
          {!logsLoading && logsError !== null && <ErrorState message={logsError} />}
          {!logsLoading && logsError === null && logs !== null && logs.length === 0 && (
            <EmptyState title="No log entries" hint="This job has not produced any logs yet." />
          )}
          {!logsLoading &&
            logsError === null &&
            logs?.map((entry) => (
              <div key={entry.id} className={`log-line log-line--${entry.level}`}>
                <div className="log-line__meta">
                  <span className="log-line__level">{entry.level}</span>
                  <span>{formatTimestamp(entry.created_at)}</span>
                  {entry.chapter_index !== null && <span>ch. {entry.chapter_index}</span>}
                </div>
                <div className="log-line__msg">{entry.message}</div>
              </div>
            ))}
        </div>
      </Dialog>

      {exportJob !== null && (
        <ExportDialog
          job={exportJob}
          open
          onClose={() => {
            setExportJob(null);
            void refresh(); // harmless refresh keeps the concurrency badges fresh
          }}
          onExported={() => void fetchExports()}
        />
      )}

      {readerExport !== null && (
        <EpubReader
          open
          exportId={readerExport.id}
          title={readerExport.file_name}
          onClose={() => setReaderExport(null)}
        />
      )}
    </div>
  );
}
