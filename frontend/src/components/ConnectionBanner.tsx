import { useEffect, useState } from 'react';
import { getBootstrap, SIDECAR_STATUS_EVENT, USE_MOCK_DATA } from '../lib/config';
import { health } from '../lib/dataService';
import { cx } from '../lib/cx';

/** How often the banner re-probes the sidecar (matches the queue poll cadence). */
const POLL_INTERVAL_MS = 2000;

/**
 * Sidebar footer chip showing sidecar connection state.
 * - Mock mode without a bootstrap: "Mock data"
 * - Bootstrap present: "Sidecar connected: true" (green) / "false" (red),
 *   updated live via the SIDECAR_STATUS_EVENT custom event.
 */
export function ConnectionBanner() {
  const bootstrap = getBootstrap();
  const [connected, setConnected] = useState<boolean | null>(bootstrap ? true : null);

  useEffect(() => {
    function onStatus(event: Event) {
      setConnected(Boolean((event as CustomEvent<unknown>).detail));
    }
    window.addEventListener(SIDECAR_STATUS_EVENT, onStatus);
    return () => window.removeEventListener(SIDECAR_STATUS_EVENT, onStatus);
  }, []);

  // The shell injects the bootstrap global asynchronously — it can land after
  // this component mounted — and nothing currently dispatches the DOM event
  // above, so a mount-time snapshot would show a stale "false" forever while
  // every view works fine (api.ts reads the global lazily per request).
  // Poll instead: re-read the global, then probe /api/health (the one
  // unauthenticated route) so the chip reflects reality within one interval.
  useEffect(() => {
    if (USE_MOCK_DATA && !getBootstrap()) return; // mock chip renders below
    let cancelled = false;
    async function poll() {
      if (!getBootstrap()) {
        if (!cancelled) setConnected(false);
        return;
      }
      try {
        await health();
        if (!cancelled) setConnected(true);
      } catch {
        if (!cancelled) setConnected(false);
      }
    }
    void poll();
    const timer = window.setInterval(() => void poll(), POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  if (USE_MOCK_DATA && !bootstrap) {
    return (
      <div className="conn conn--mock" role="status">
        <span className="conn__dot" />
        Mock data
      </div>
    );
  }

  const ok = connected === true;
  return (
    <div className={cx('conn', ok ? 'conn--ok' : 'conn--off')} role="status">
      <span className="conn__dot" />
      Sidecar connected: {ok ? 'true' : 'false'}
    </div>
  );
}
