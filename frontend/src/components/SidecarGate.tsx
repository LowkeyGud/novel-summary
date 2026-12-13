import { useEffect, useState } from 'react';
import { getBootstrap, USE_MOCK_DATA } from '../lib/config';
import { health } from '../lib/dataService';

export interface SidecarGateProps {
  /** App shell rendered once the sidecar is confirmed ready. */
  children: React.ReactNode;
}

type GateStatus = 'waiting' | 'connecting' | 'ready' | 'mock' | 'failed';

const POLL_INTERVAL_MS = 700;
const TIMEOUT_SECONDS = 30;

/**
 * Full-screen boot gate: the sidecar takes a few seconds to start (spawn +
 * Python interpreter + DB init) and the Tauri shell injects the port/token
 * handshake asynchronously. While we are not yet talking to the sidecar the
 * app shows a calm loading screen — phase + elapsed seconds — instead of a
 * blank window or half-rendered views erroring out.
 *
 * Phases: waiting (no handshake yet) → connecting (handshake present, first
 * /api/health probe pending) → ready (children render). Mock mode with no
 * bootstrap renders immediately.
 */
export function SidecarGate({ children }: SidecarGateProps) {
  const [status, setStatus] = useState<GateStatus>(() =>
    USE_MOCK_DATA && !getBootstrap() ? 'mock' : 'waiting',
  );
  const [startedAt, setStartedAt] = useState(() => Date.now());
  const [elapsed, setElapsed] = useState(0);
  const [failureReason, setFailureReason] = useState<string | null>(null);

  // Listen to sidecar-status Tauri event and check current status on mount
  useEffect(() => {
    let unlisten: (() => void) | undefined;
    if (
      typeof window !== 'undefined' &&
      (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__
    ) {
      import('@tauri-apps/api/core')
        .then(({ invoke }) => invoke<{ connected: boolean; reason?: string } | null>('get_sidecar_status'))
        .then((current) => {
          if (current && !current.connected) {
            setFailureReason(current.reason || 'Backend service failed to start.');
            setStatus('failed');
          }
        })
        .catch(() => undefined);

      import('@tauri-apps/api/event')
        .then(({ listen }) => {
          return listen<{ connected: boolean; reason?: string }>('sidecar-status', (event) => {
            if (!event.payload.connected) {
              setFailureReason(event.payload.reason || 'Backend service failed to start.');
              setStatus('failed');
            }
          });
        })
        .then((fn) => {
          unlisten = fn;
        })
        .catch(() => undefined);
    }
    return () => {
      if (unlisten) unlisten();
    };
  }, []);

  useEffect(() => {
    if (status === 'ready' || status === 'mock' || status === 'failed') return;
    let cancelled = false;

    async function poll() {
      if (!getBootstrap()) {
        if (!cancelled && status !== 'waiting') setStatus('waiting');
        return;
      }
      if (!cancelled && status !== 'connecting') setStatus('connecting');
      try {
        await health();
        if (!cancelled) setStatus('ready');
      } catch {
        // Stay in "connecting" — the sidecar process may still be initializing.
        if (!cancelled && status !== 'connecting') setStatus('connecting');
      }
    }

    void poll();
    const timer = window.setInterval(() => void poll(), POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [status]);

  useEffect(() => {
    if (status === 'ready' || status === 'mock' || status === 'failed') return;
    const timer = window.setInterval(() => {
      const sec = Math.floor((Date.now() - startedAt) / 1000);
      setElapsed(sec);
      if (sec >= TIMEOUT_SECONDS && !getBootstrap()) {
        setFailureReason('Startup timed out after 30 seconds without backend handshake.');
        setStatus('failed');
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [status, startedAt]);

  if (status === 'ready' || status === 'mock') return <>{children}</>;

  if (status === 'failed') {
    return (
      <div className="sidecar-gate" role="alert" aria-live="assertive">
        <div className="sidecar-gate__card">
          <h1 className="sidecar-gate__title">NovelSummary</h1>
          <p className="sidecar-gate__phase" style={{ color: 'var(--danger-fg)' }}>
            Backend service unavailable
          </p>
          <p
            className="sidecar-gate__hint"
            style={{
              whiteSpace: 'pre-wrap',
              textAlign: failureReason?.includes('\n') ? 'left' : 'center',
              maxHeight: '220px',
              overflowY: 'auto',
              fontSize: '12px',
            }}
          >
            {failureReason || 'The Python backend engine could not be contacted.'}
          </p>
          <div style={{ display: 'flex', gap: '8px', justifyContent: 'center', marginTop: '16px', flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => {
                setFailureReason(null);
                setElapsed(0);
                setStartedAt(Date.now());
                setStatus('waiting');
                if (
                  typeof window !== 'undefined' &&
                  (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__
                ) {
                  import('@tauri-apps/api/core')
                    .then(({ invoke }) => invoke('retry_sidecar'))
                    .catch(() => undefined);
                }
              }}
            >
              Retry
            </button>
            <button
              type="button"
              className="btn btn--secondary"
              onClick={() => setStatus('mock')}
            >
              Continue in Offline Mode
            </button>
            {failureReason && (
              <button
                type="button"
                className="btn btn--secondary"
                onClick={() => {
                  void navigator.clipboard?.writeText(failureReason);
                }}
              >
                Copy Diagnostics
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  const phase =
    status === 'waiting'
      ? 'Starting the NovelSummary engine…'
      : 'Connecting to the NovelSummary engine…';
  const hint =
    status === 'waiting'
      ? 'The local service is launching — this takes a few seconds.'
      : 'Service is up — verifying the connection.';

  return (
    <div className="sidecar-gate" role="status" aria-live="polite">
      <div className="sidecar-gate__card">
        <div className="sidecar-gate__spinner" aria-hidden />
        <h1 className="sidecar-gate__title">NovelSummary</h1>
        <p className="sidecar-gate__phase">{phase}</p>
        <p className="sidecar-gate__hint">{hint}</p>
        <p className="sidecar-gate__elapsed">{elapsed}s</p>
        <div className="sidecar-gate__bar" aria-hidden>
          <div className="sidecar-gate__bar-fill sidecar-gate__bar-fill--indeterminate" />
        </div>
      </div>
    </div>
  );
}
