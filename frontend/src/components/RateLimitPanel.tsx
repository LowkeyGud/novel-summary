/**
 * RateLimitPanel — live dashboard for the sidecar's anti-abuse guard
 * (GET /api/summarizer/limits via dataService).
 *
 * Fetches once on mount, then re-checks every 10 s: each tick first asks
 * listJobs() (cheap) whether a job is in an active phase and only then hits
 * the limits endpoint, so the sidecar is polled exactly while it can be
 * making AI calls and is left alone while idle.
 */
import { useEffect, useRef, useState } from 'react';
import type { JobStatus, SummarizerLimitsResponse } from '../../../contracts/entities';
import { apiErrorMessage } from '../lib/api';
import * as dataService from '../lib/dataService';
import { Button } from './Button';

const POLL_INTERVAL_MS = 10_000;

/** Job phases during which the summarizer actively talks to the AI site. */
const ACTIVE_JOB_STATUSES: ReadonlySet<JobStatus> = new Set<JobStatus>([
  'QUEUED',
  'SCRAPING',
  'SUMMARIZING',
  'EXPORTING',
]);

/** Canonical leading tokens of circuit_reason shown as stable codes. */
const ERROR_CODES: ReadonlySet<string> = new Set([
  'login_required',
  'captcha_required',
  'access_blocked',
  'selectors_stale',
  'timeout',
  'empty_response',
  'validation_failed',
  'quota_exceeded',
  'circuit_open',
  'browser_unavailable',
]);

/**
 * Stable code from the leading "code:" token of circuit_reason; falls back to
 * the raw reason (or "—" when there is none) so unknown codes stay visible.
 */
function lastErrorCode(reason: string | null): string {
  if (reason === null || reason.trim() === '') return '—';
  const colon = reason.indexOf(':');
  const leading = (colon === -1 ? reason : reason.slice(0, colon)).trim();
  return ERROR_CODES.has(leading) ? leading : reason;
}

type ResetState = 'idle' | 'resetting' | 'success' | 'unavailable';

export function RateLimitPanel() {
  const [limits, setLimits] = useState<SummarizerLimitsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [resetState, setResetState] = useState<ResetState>('idle');

  // Guards setState from the in-flight reset handler after unmount.
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let tickInFlight = false;

    async function fetchLimits() {
      try {
        const fresh = await dataService.getSummarizerLimits();
        if (cancelled) return;
        setLimits(fresh);
        setError(null);
      } catch (err: unknown) {
        if (!cancelled) setError(apiErrorMessage(err));
      }
    }

    /** Activity check first (cheap); the limits fetch only runs while active. */
    async function tick() {
      if (tickInFlight || cancelled) return;
      tickInFlight = true;
      try {
        const jobs = await dataService.listJobs();
        if (cancelled) return;
        const active = jobs.jobs.some((job) => ACTIVE_JOB_STATUSES.has(job.status));
        if (active) await fetchLimits();
      } catch {
        // Jobs list unavailable (e.g. sidecar restarting) — retry next tick.
      } finally {
        tickInFlight = false;
      }
    }

    void fetchLimits();
    const timer = window.setInterval(() => void tick(), POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [reloadNonce]);

  async function handleReset() {
    setResetState('resetting');
    try {
      // Agent A's endpoint may not be merged yet — ANY rejection means the
      // reset button cannot work right now.
      await dataService.resetSummarizerCircuit();
      if (!mountedRef.current) return;
      setResetState('success');
      try {
        const fresh = await dataService.getSummarizerLimits();
        if (!mountedRef.current) return;
        setLimits(fresh);
        setError(null);
      } catch (err: unknown) {
        if (!mountedRef.current) return;
        setError(apiErrorMessage(err));
      }
    } catch {
      if (!mountedRef.current) return;
      setResetState('unavailable');
    }
  }

  return (
    <div className="ratelimit" aria-live="polite">
      {limits === null && error === null && (
        <span className="ratelimit__hint">Loading limits…</span>
      )}

      {limits !== null && (
        <dl className="ratelimit__grid">
          {/* The "Daily quota used" row was removed — the app is an
            * unlimited-use case and the sidecar no longer enforces a quota. */}
          <div className="ratelimit__row">
            <dt className="ratelimit__term">Min interval</dt>
            <dd className="ratelimit__detail">
              <span className="ratelimit__value">{limits.min_interval_seconds}s</span>
              <span className="ratelimit__hint">+ 0–8s jitter</span>
            </dd>
          </div>
          <div className="ratelimit__row">
            <dt className="ratelimit__term">Cooldown</dt>
            <dd className="ratelimit__detail">
              <span className="ratelimit__value">
                {limits.chats_since_cooldown} / {limits.cooldown_calls} chats
              </span>
              <span className="ratelimit__hint">
                before next cooldown · {limits.cooldowns_applied} applied
              </span>
            </dd>
          </div>
          <div className="ratelimit__row">
            <dt className="ratelimit__term">Circuit</dt>
            <dd className="ratelimit__detail">
              <span className="ratelimit__value">
                <span
                  className={`ratelimit__dot ${
                    limits.circuit_open ? 'ratelimit__dot--fail' : 'ratelimit__dot--ok'
                  }`}
                  aria-hidden
                />
                {limits.circuit_open ? 'OPEN' : 'CLOSED'}
              </span>
              {limits.circuit_open && limits.circuit_reason !== null && (
                <span className="ratelimit__hint">{limits.circuit_reason}</span>
              )}
            </dd>
          </div>
          <div className="ratelimit__row">
            <dt className="ratelimit__term">Consecutive failures</dt>
            <dd className="ratelimit__detail">
              <span className="ratelimit__value">{limits.consecutive_failures}</span>
            </dd>
          </div>
          <div className="ratelimit__row">
            <dt className="ratelimit__term">Last error</dt>
            <dd className="ratelimit__detail">
              <span className="ratelimit__value">{lastErrorCode(limits.circuit_reason)}</span>
            </dd>
          </div>
        </dl>
      )}

      {limits !== null && limits.circuit_open && (
        <div className="ratelimit__actions">
          <Button
            variant="secondary"
            size="sm"
            disabled={resetState === 'resetting'}
            onClick={() => void handleReset()}
          >
            {resetState === 'resetting' ? 'Resetting…' : 'Reset circuit'}
          </Button>
        </div>
      )}

      {resetState === 'success' && (
        <span className="ratelimit__note ratelimit__note--ok" role="status">
          Circuit reset.
        </span>
      )}
      {resetState === 'unavailable' && (
        <span className="ratelimit__note ratelimit__note--fail" role="alert">
          Reset endpoint not available — restart the job to reset the circuit.
        </span>
      )}

      {error !== null && (
        <div className="ratelimit__error">
          <span className="field__error" role="alert">
            {error}
          </span>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setReloadNonce((n) => n + 1)}
          >
            Retry
          </Button>
        </div>
      )}

      <span className="ratelimit__hint">
        Auto-refreshes every 10 s while a job is running.
      </span>
    </div>
  );
}
