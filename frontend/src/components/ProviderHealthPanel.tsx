/**
 * ProviderHealthPanel — Phase 2 observability dashboard for each provider
 * profile (GET /api/summarizer/health via dataService).
 *
 * Shows the last Doctor v2 result, success rate, chapter attempt counts,
 * average response latency, and most recent error per provider.
 */
import { useCallback, useEffect, useState } from 'react';
import type { ProviderHealthRecord } from '../../../contracts/entities';
import { apiErrorMessage } from '../lib/api';
import * as dataService from '../lib/dataService';
import { Button } from './Button';

export interface ProviderHealthPanelProps {
  /** Incrementing key from parent after Doctor v2 or preset changes to refresh metrics. */
  refreshKey?: number;
}

function formatSuccessRate(record: ProviderHealthRecord): string {
  const total = record.success_count + record.failure_count;
  if (total <= 0) return '—';
  const rate = record.success_rate ?? record.success_count / total;
  return `${Math.round(rate * 1000) / 10}% (${record.success_count}/${total})`;
}

function formatDuration(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return '—';
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.round(ms)} ms`;
}

function formatTimestamp(iso: string | null): string {
  if (!iso) return 'Never';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString();
}

function doctorBadgeClass(status: string | null): string {
  if (status === 'pass') return 'badge badge--success';
  if (status === 'warn') return 'badge badge--warning';
  if (status === 'fail') return 'badge badge--danger';
  return 'badge';
}

export function ProviderHealthPanel({ refreshKey = 0 }: ProviderHealthPanelProps) {
  const [providers, setProviders] = useState<ProviderHealthRecord[] | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await dataService.getSummarizerHealth();
      setProviders(res.providers);
      setActiveId(res.active_provider_id);
      setError(null);
    } catch (err: unknown) {
      setError(apiErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  return (
    <div className="health-panel">
      <div className="health-panel__head">
        <p className="muted settings__note">
          Per-provider reliability tracked across Doctor v2 runs and live chapter summaries.
        </p>
        <Button size="sm" variant="secondary" onClick={() => void load()} disabled={loading}>
          {loading ? 'Refreshing…' : 'Refresh'}
        </Button>
      </div>

      {error !== null && providers === null ? (
        <p className="field__error" role="alert">
          {error}
        </p>
      ) : providers === null ? (
        <p className="muted">Loading provider health…</p>
      ) : providers.length === 0 ? (
        <p className="muted">
          No provider metrics recorded yet. Run Doctor v2 or run a summarization job to populate
          provider health.
        </p>
      ) : (
        <ul className="health-grid">
          {providers.map((item) => {
            const isActive = activeId !== null && item.provider_id === activeId;
            return (
              <li
                key={item.provider_id}
                className={`health-card${isActive ? ' health-card--active' : ''}`}
              >
                <div className="health-card__top">
                  <div>
                    <strong className="health-card__title">
                      {item.provider_name || item.provider_id}
                    </strong>{' '}
                    <code className="health-card__id">{item.provider_id}</code>
                  </div>
                  <div className="health-card__badges">
                    {isActive && <span className="badge badge--success">Active</span>}
                    <span className={doctorBadgeClass(item.last_doctor_status)}>
                      Doctor: {item.last_doctor_status ?? 'untested'}
                    </span>
                  </div>
                </div>

                <dl className="health-card__metrics">
                  <div>
                    <dt>Success rate</dt>
                    <dd>{formatSuccessRate(item)}</dd>
                  </div>
                  <div>
                    <dt>Avg response</dt>
                    <dd>{formatDuration(item.avg_response_ms)}</dd>
                  </div>
                  <div>
                    <dt>Last doctor check</dt>
                    <dd>{formatTimestamp(item.last_doctor_at)}</dd>
                  </div>
                  <div>
                    <dt>Updated</dt>
                    <dd>{formatTimestamp(item.updated_at)}</dd>
                  </div>
                </dl>

                {item.last_doctor_message && (
                  <p className="muted health-card__msg">{item.last_doctor_message}</p>
                )}
                {item.last_error && (
                  <p className="field__error health-card__err">Last error: {item.last_error}</p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
