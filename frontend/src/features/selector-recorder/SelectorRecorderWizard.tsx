import React, { useState } from 'react';

export interface SelectorRecorderWizardProps {
  providerId: string;
  onSaved?: (providerId: string) => void;
  apiBaseUrl?: string;
}

const STEPS = [
  'Click the message box',
  'Type or paste anything (e.g. hello), then press Send',
  'Wait for the reply to finish, then click inside the reply text',
  'Click the Copy button under the reply (Skip if none)',
  'Optional: Click New chat',
  'Optional: Click your profile picture',
];

export const SelectorRecorderWizard: React.FC<SelectorRecorderWizardProps> = ({
  providerId,
  onSaved,
  apiBaseUrl = '',
}) => {
  const [active, setActive] = useState(false);
  const [step, setStep] = useState(0);
  const [status, setStatus] = useState<string>('Ready to teach selectors');

  const start = async () => {
    setActive(true);
    setStep(1);
    setStatus('Recorder active — follow the steps in the browser');
    await fetch(`${apiBaseUrl}/api/recorder/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider_id: providerId }),
    });
  };

  const validateAndSave = async () => {
    setStatus('Validating recorded selectors…');
    await fetch(`${apiBaseUrl}/api/recorder/validate`, { method: 'POST' });
    await fetch(`${apiBaseUrl}/api/recorder/save`, { method: 'POST' });
    setActive(false);
    setStatus('Saved!');
    onSaved?.(providerId);
  };

  return (
    <div className="ns-recorder-wizard" style={{ padding: '16px', borderRadius: '12px', border: '1px solid var(--border-subtle, #27272a)' }}>
      <h3 style={{ margin: '0 0 8px 0', fontSize: '16px' }}>Teach Mode ({providerId})</h3>
      <p style={{ margin: '0 0 12px 0', fontSize: '13px', opacity: 0.8 }}>{status}</p>
      {!active ? (
        <button type="button" onClick={start}>Start Teach Mode</button>
      ) : (
        <div>
          <ol style={{ paddingLeft: '20px', fontSize: '13px' }}>
            {STEPS.map((label, idx) => (
              <li key={label} style={{ fontWeight: step === idx + 1 ? 600 : 400, marginBottom: '4px' }}>
                {label}
              </li>
            ))}
          </ol>
          <div style={{ display: 'flex', gap: '8px', marginTop: '12px' }}>
            <button type="button" onClick={() => setStep((s) => Math.min(STEPS.length, s + 1))}>Next Step</button>
            <button type="button" onClick={validateAndSave}>Validate &amp; Save</button>
          </div>
        </div>
      )}
    </div>
  );
};
