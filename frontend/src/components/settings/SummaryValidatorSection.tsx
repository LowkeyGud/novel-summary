import { useEffect, useState } from 'react';
import * as dataService from '../../lib/dataService';

export interface ValidatorRules {
  check_empty: boolean;
  check_error_markers: boolean;
  check_echo: boolean;
  check_length: boolean;
  check_continue_stub: boolean;
  check_language: boolean;
}

const DEFAULT_RULES: ValidatorRules = {
  check_empty: true,
  check_error_markers: true,
  check_echo: true,
  check_length: true,
  check_continue_stub: true,
  check_language: true,
};

const RULE_ITEMS: { key: keyof ValidatorRules; label: string; description: string }[] = [
  {
    key: 'check_empty',
    label: 'Empty response guard',
    description: 'Reject blank or whitespace-only replies.',
  },
  {
    key: 'check_error_markers',
    label: 'Refusal & error marker guard',
    description: 'Reject model refusals ("I cannot", "As an AI") and site/rate-limit error banners.',
  },
  {
    key: 'check_echo',
    label: 'Chapter echo guard',
    description: 'Reject replies that parrot the chapter text back verbatim (disable for translations/rewrites).',
  },
  {
    key: 'check_length',
    label: 'Length bounds & ratio guard',
    description: 'Enforce 80–2000 character bounds and chapter length ratio limits (already skipped for custom prompts).',
  },
  {
    key: 'check_continue_stub',
    label: 'Continue-stub guard',
    description: 'Reject non-answer stubs like "Continue..." or "More".',
  },
  {
    key: 'check_language',
    label: 'Output language guard',
    description: 'Reject replies that do not match the configured output language.',
  },
];

export function SummaryValidatorSection() {
  const [enabled, setEnabled] = useState(true);
  const [rules, setRules] = useState<ValidatorRules>(DEFAULT_RULES);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    dataService
      .getSettings()
      .then((res) => {
        if (!active) return;
        const map = new Map(res.settings.map((s) => [s.key, s.value]));
        const rawEnabled = map.get('summarizer.validator_enabled');
        if (typeof rawEnabled === 'string') {
          try {
            const parsed = JSON.parse(rawEnabled);
            if (typeof parsed === 'boolean') setEnabled(parsed);
          } catch {
            // keep default
          }
        }
        const rawRules = map.get('summarizer.validator_rules');
        if (typeof rawRules === 'string') {
          try {
            const parsed = JSON.parse(rawRules);
            if (parsed && typeof parsed === 'object') {
              setRules({ ...DEFAULT_RULES, ...parsed });
            }
          } catch {
            // keep default
          }
        }
        setLoaded(true);
      })
      .catch(() => {
        if (active) setLoaded(true);
      });
    return () => {
      active = false;
    };
  }, []);

  async function toggleMaster(next: boolean) {
    setEnabled(next);
    setSaving(true);
    try {
      await dataService.updateSetting({ key: 'summarizer.validator_enabled', value: JSON.stringify(next) });
    } finally {
      setSaving(false);
    }
  }

  async function toggleRule(key: keyof ValidatorRules, next: boolean) {
    const updated = { ...rules, [key]: next };
    setRules(updated);
    setSaving(true);
    try {
      await dataService.updateSetting({ key: 'summarizer.validator_rules', value: JSON.stringify(updated) });
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="settings__section card" style={{ marginTop: 'var(--space-4, 16px)' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '12px' }}>
        <div>
          <h2 className="settings__section-title">Summary validator</h2>
          <p className="field__hint">
            Automatically checks AI replies before saving. Turn off completely or disable individual
            guards (e.g. Echo guard) when using custom prompts.
          </p>
        </div>
        <label className="settings__toggle" style={{ display: 'flex', alignItems: 'center', gap: '8px', cursor: 'pointer', whiteSpace: 'nowrap' }}>
          <input
            type="checkbox"
            checked={enabled}
            disabled={!loaded || saving}
            onChange={(e) => toggleMaster(e.target.checked)}
          />
          <span>{enabled ? 'Enabled' : 'Disabled'}</span>
        </label>
      </div>

      <div
        style={{
          marginTop: '14px',
          display: 'grid',
          gap: '10px',
          opacity: enabled ? 1 : 0.5,
          pointerEvents: enabled ? 'auto' : 'none',
        }}
      >
        {RULE_ITEMS.map((item) => (
          <label
            key={item.key}
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: '10px',
              padding: '8px 10px',
              borderRadius: '6px',
              border: '1px solid var(--border-subtle)',
              cursor: 'pointer',
            }}
          >
            <input
              type="checkbox"
              checked={rules[item.key]}
              disabled={!loaded || !enabled || saving}
              onChange={(e) => toggleRule(item.key, e.target.checked)}
              style={{ marginTop: '3px' }}
            />
            <div>
              <div style={{ fontWeight: 500, fontSize: '0.92rem' }}>{item.label}</div>
              <div className="field__hint" style={{ marginTop: '2px' }}>
                {item.description}
              </div>
            </div>
          </label>
        ))}
      </div>
    </section>
  );
}
