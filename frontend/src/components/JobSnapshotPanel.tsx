import type { JobConfigSnapshot } from '../../../contracts/entities';
import { Chip } from './ui';

export interface JobSnapshotPanelProps {
  snapshot?: JobConfigSnapshot | null;
}

export function JobSnapshotPanel({ snapshot }: JobSnapshotPanelProps) {
  if (!snapshot) {
    return (
      <div className="job-snapshot-panel">
        <span className="text-muted">Settings snapshot unavailable for this legacy job.</span>
      </div>
    );
  }

  const allocations = snapshot.provider_allocation ?? [];
  const multiProvider = allocations.length > 1;

  return (
    <div className="job-snapshot-panel" aria-label="Settings used by this job">
      <div className="job-snapshot-panel__header">
        <strong>Settings used by this job</strong>
        {snapshot.backfilled && <Chip variant="neutral">Backfilled</Chip>}
      </div>
      <dl className="job-snapshot-grid">
        <div>
          <dt>Preset</dt>
          <dd>{snapshot.preset_id}</dd>
        </div>
        <div>
          <dt>Prompt hash</dt>
          <dd>
            <code>{snapshot.resolved_prompt_hash ?? '—'}</code>
          </dd>
        </div>
        <div>
          <dt>Provider</dt>
          <dd>
            {multiProvider
              ? allocations.map((a) => `${a.provider_id} (${a.lanes} tabs)`).join(', ')
              : snapshot.provider_id}
            {snapshot.provider_profile_version ? ` (v${snapshot.provider_profile_version})` : ''}
          </dd>
        </div>
        <div>
          <dt>Browser</dt>
          <dd>
            {multiProvider
              ? allocations.map((a) => a.browser_id ?? a.provider_id).join(', ')
              : (snapshot.browser_id ?? 'msedge')}{' '}
            ({snapshot.browser_mode ?? 'headed'})
          </dd>
        </div>
        <div>
          <dt>Lanes</dt>
          <dd>{snapshot.lanes}</dd>
        </div>
        <div>
          <dt>Language / Length</dt>
          <dd>
            {snapshot.language} · {snapshot.length_target ?? 'medium'}
          </dd>
        </div>
      </dl>
    </div>
  );
}
