import { useState } from 'react';
import type { BootTraceResponse } from '../../../contracts/entities';
import { apiErrorMessage } from '../lib/api';
import * as dataService from '../lib/dataService';
import { Button } from './Button';

export function BootTracePanel() {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [trace, setTrace] = useState<BootTraceResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleToggle() {
    const next = !open;
    setOpen(next);
    if (next && !trace && !loading) {
      setLoading(true);
      try {
        const res = await dataService.getBootTrace();
        setTrace(res);
        setError(null);
      } catch (err) {
        setError(apiErrorMessage(err));
      } finally {
        setLoading(false);
      }
    }
  }

  return (
    <div style={{ marginTop: 12 }}>
      <Button size="sm" variant="ghost" onClick={() => void handleToggle()}>
        {open ? 'Hide startup trace (diagnostics)' : 'Startup trace (diagnostics)'}
      </Button>
      {open && (
        <div style={{ marginTop: 8 }}>
          {loading && <p className="field__hint">Loading boot trace…</p>}
          {error && (
            <p className="field__error" role="alert">
              {error}
            </p>
          )}
          {trace && (
            <div style={{ overflowX: 'auto' }}>
              <p className="field__hint">
                Total sidecar boot: <strong>{trace.total_ms.toFixed(1)} ms</strong>
              </p>
              <table className="table" style={{ fontSize: 'var(--text-xs)', fontVariantNumeric: 'tabular-nums' }}>
                <thead>
                  <tr>
                    <th scope="col">Stage</th>
                    <th scope="col">Time (ms)</th>
                    <th scope="col">Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {trace.stages.map((s) => (
                    <tr key={s.stage}>
                      <td><code>{s.stage}</code></td>
                      <td>{s.ms_since_start.toFixed(1)}</td>
                      <td>{s.detail}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
