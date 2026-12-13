import { useEffect, useState } from 'react';
import { CheckCircle2, AlertTriangle, XCircle, Info, RefreshCw, Copy } from 'lucide-react';
import { apiErrorMessage } from '../lib/api';
import * as dataService from '../lib/dataService';
import type { SelfcheckItem } from '../lib/dataService';
import { Button } from './Button';

type SelfcheckItemWithAction = Omit<SelfcheckItem, 'status'> & {
  status: 'ok' | 'info' | 'warn' | 'error';
  fix_action?: string | null;
};

export interface SelfcheckSectionProps {
  onRunFix?: (fixId: string) => void;
}

export function SelfcheckSection({ onRunFix }: SelfcheckSectionProps) {
  const [checks, setChecks] = useState<SelfcheckItemWithAction[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  async function runCheck() {
    setLoading(true);
    setError(null);
    try {
      const res = await dataService.getSystemSelfcheck();
      setChecks(res.checks as SelfcheckItemWithAction[]);
    } catch (err) {
      setError(apiErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  function copyDiagnostics() {
    if (!checks) return;
    const text = checks
      .map((c) => `[${c.status.toUpperCase()}] ${c.id}: ${c.detail}`)
      .join('\n');
    void navigator.clipboard?.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  useEffect(() => {
    void runCheck();
  }, []);

  return (
    <div>
      <div className="settings__inline-actions" style={{ marginBottom: 12 }}>
        <Button size="sm" variant="secondary" disabled={loading} onClick={() => void runCheck()}>
          <RefreshCw size={13} aria-hidden="true" />
          {loading ? 'Running self-check…' : 'Run again'}
        </Button>
        {checks && checks.length > 0 && (
          <Button size="sm" variant="ghost" onClick={copyDiagnostics}>
            <Copy size={13} aria-hidden="true" />
            {copied ? 'Copied!' : 'Copy diagnostics'}
          </Button>
        )}
      </div>

      {error && (
        <p className="field__error" role="alert">
          {error}
        </p>
      )}

      {checks && (
        <ul className="selfcheck-list" style={{ listStyle: 'none', padding: 0, margin: 0, display: 'grid', gap: 8 }}>
          {checks.map((c) => (
            <li
              key={c.id}
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 12,
                padding: '10px 12px',
                borderRadius: 'var(--radius-md)',
                border: '1px solid var(--border-subtle)',
                background: 'var(--surface-1)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                {c.status === 'ok' && <CheckCircle2 size={16} color="var(--success-fg)" aria-hidden="true" />}
                {c.status === 'info' && <Info size={16} color="var(--info-fg)" aria-hidden="true" />}
                {c.status === 'warn' && <AlertTriangle size={16} color="var(--warning-fg)" aria-hidden="true" />}
                {c.status === 'error' && <XCircle size={16} color="var(--danger-fg)" aria-hidden="true" />}
                <div>
                  <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600 }}>
                    <code>{c.id}</code>
                  </div>
                  <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>{c.detail}</div>
                </div>
              </div>
              {(c.fix_action || c.fix) && onRunFix && (
                <Button size="sm" variant="secondary" onClick={() => onRunFix((c.fix_action || c.fix)!)}>
                  Fix
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
