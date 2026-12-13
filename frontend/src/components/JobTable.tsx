import type { JobWithProgress } from '../../../contracts/entities';
import type { JobStatus } from '../../../contracts/entities';
import { jobProgress } from '../lib/jobProgress';
import { Badge } from './Badge';
import { Button } from './Button';
import { ProgressBar } from './ProgressBar';
import { Tooltip } from './Tooltip';
import { FileTextIcon, PauseIcon, PlayIcon, RefreshIcon, XIcon } from './icons';

export type JobAction = 'pause' | 'resume' | 'cancel' | 'retry';

export interface JobTableProps {
  jobs: JobWithProgress[];
  onAction: (job: JobWithProgress, action: JobAction) => void;
  onViewLogs: (job: JobWithProgress) => void;
}

/** Action buttons shown conditionally by job status. */
function actionsForStatus(status: JobStatus): JobAction[] {
  switch (status) {
    case 'QUEUED':
      return ['cancel'];
    case 'SCRAPING':
    case 'SUMMARIZING':
    case 'EXPORTING':
      return ['pause', 'cancel'];
    case 'PAUSED':
    case 'NEEDS_ATTENTION':
    case 'INTERRUPTED':
      return ['resume', 'cancel'];
    case 'FAILED':
      return ['retry', 'cancel'];
    case 'CANCELLED':
      return ['retry'];
    case 'DONE':
      return [];
  }
}

const ACTION_LABELS: Record<JobAction, string> = {
  pause: 'Pause job',
  resume: 'Resume job',
  cancel: 'Cancel job',
  retry: 'Retry failed chapters',
};

function ActionIcon({ action }: { action: JobAction }) {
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

/** Job queue table: id, Novel, Range, Phase, Progress, Status, Actions. */
export function JobTable({ jobs, onAction, onViewLogs }: JobTableProps) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th scope="col" className="table__num">ID</th>
            <th scope="col">Novel</th>
            <th scope="col" className="table__num">Range</th>
            <th scope="col">Phase</th>
            <th scope="col">Progress</th>
            <th scope="col">Status</th>
            <th scope="col" style={{ textAlign: 'right' }}>
              Actions
            </th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((job) => {
            const actions = actionsForStatus(job.status);
            const progress = jobProgress(job);
            return (
              <tr key={job.id}>
                <td className="table__num">#{job.id}</td>
                <td className="table__title" title={job.novel_title ?? undefined}>
                  {job.novel_title ?? '—'}
                </td>
                <td className="table__num">
                  {job.start_chapter_index}–{job.end_chapter_index}
                </td>
                <td>{job.current_phase ?? '—'}</td>
                <td className="table__progress-cell">
                  <ProgressBar done={progress.done} total={progress.total} label={progress.label} />
                </td>
                <td>
                  <Badge status={job.status} />
                </td>
                <td>
                  <div className="table__actions">
                    {actions.map((action) => (
                      <Tooltip key={action} label={ACTION_LABELS[action]}>
                        <Button
                          size="sm"
                          variant={action === 'cancel' ? 'danger' : 'ghost'}
                          className="btn--icon"
                          aria-label={`${ACTION_LABELS[action]} (job ${job.id})`}
                          onClick={() => onAction(job, action)}
                        >
                          <ActionIcon action={action} />
                        </Button>
                      </Tooltip>
                    ))}
                    <Tooltip label="View job logs">
                      <Button
                        size="sm"
                        variant="ghost"
                        className="btn--icon"
                        aria-label={`View logs for job ${job.id}`}
                        onClick={() => onViewLogs(job)}
                      >
                        <FileTextIcon size={13} />
                      </Button>
                    </Tooltip>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
