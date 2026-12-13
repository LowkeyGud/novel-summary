import { useEffect, useState } from 'react';
import type {
  BrowserChoiceInfo,
  BrowserInstall,
  BrowserInstallationsResponse,
} from '../../../contracts/entities';
import { apiErrorMessage } from '../lib/api';
import * as dataService from '../lib/dataService';
import { Button } from './Button';
import { useToast } from './Toast';

interface PurposeBlockProps {
  title: string;
  scope: 'scraper' | 'ai_automation';
  settingKey: 'browser.scraper_choice' | 'browser.ai_choice';
  browsers: BrowserInstall[];
  current: BrowserChoiceInfo;
  onSaved: () => void;
}

function PurposeBlock({ title, scope, settingKey, browsers, current, onSaved }: PurposeBlockProps) {
  const { toast } = useToast();
  const [mode, setMode] = useState<'auto' | 'browser' | 'custom'>(
    current.mode === 'browser' || current.mode === 'custom' ? current.mode : 'auto',
  );
  const [browserId, setBrowserId] = useState<string>(current.id ?? browsers[0]?.id ?? '');
  const [customPath, setCustomPath] = useState<string>(current.path ?? '');
  const [saving, setSaving] = useState(false);
  const [validating, setValidating] = useState(false);
  const [validationMsg, setValidationMsg] = useState<string | null>(null);

  useEffect(() => {
    setMode(current.mode === 'browser' || current.mode === 'custom' ? current.mode : 'auto');
    if (current.id) setBrowserId(current.id);
    if (current.path) setCustomPath(current.path);
  }, [current]);

  async function saveChoice(nextMode: 'auto' | 'browser' | 'custom', nextId: string, nextPath: string) {
    setSaving(true);
    try {
      const payload =
        nextMode === 'auto'
          ? { mode: 'auto' }
          : nextMode === 'browser'
            ? { mode: 'browser', id: nextId }
            : { mode: 'custom', path: nextPath.trim() };
      await dataService.updateSetting({ key: settingKey, value: JSON.stringify(payload) });
      toast({ variant: 'success', title: `${title} browser updated` });
      onSaved();
    } catch (err) {
      toast({ variant: 'error', title: 'Could not save browser choice', description: apiErrorMessage(err) });
    } finally {
      setSaving(false);
    }
  }

  async function handleValidate() {
    setValidating(true);
    setValidationMsg(null);
    try {
      const res = await dataService.validateBrowser({
        scope,
        browser_id: mode === 'browser' ? browserId : null,
        custom_path: mode === 'custom' ? customPath.trim() || null : null,
      });
      setValidationMsg(res.ok ? `OK (${res.version ?? res.label}): ${res.message}` : res.message);
      toast({
        variant: res.ok ? 'success' : 'error',
        title: res.ok ? 'Browser validated' : 'Browser validation failed',
        description: res.message,
      });
    } catch (err) {
      const msg = apiErrorMessage(err);
      setValidationMsg(msg);
      toast({ variant: 'error', title: 'Validation error', description: msg });
    } finally {
      setValidating(false);
    }
  }

  return (
    <div className="settings__subsection" style={{ marginTop: 12 }}>
      <h3 className="settings__subsection-title">{title}</h3>
      <div className="settings__radio-group" role="radiogroup" aria-label={title}>
        <label className="settings__radio">
          <input
            type="radio"
            name={`browser-${scope}`}
            checked={mode === 'auto'}
            disabled={saving}
            onChange={() => {
              setMode('auto');
              void saveChoice('auto', browserId, customPath);
            }}
          />
          <span>Auto (recommended)</span>
        </label>
        {browsers.map((b) => (
          <label key={b.id} className="settings__radio">
            <input
              type="radio"
              name={`browser-${scope}`}
              checked={mode === 'browser' && browserId === b.id}
              disabled={saving}
              onChange={() => {
                setMode('browser');
                setBrowserId(b.id);
                void saveChoice('browser', b.id, customPath);
              }}
            />
            <span>
              {b.label} {b.version ? `(v${b.version})` : ''}
              {current.id === b.id ? ' — Active' : ''}
            </span>
          </label>
        ))}
        <label className="settings__radio">
          <input
            type="radio"
            name={`browser-${scope}`}
            checked={mode === 'custom'}
            disabled={saving}
            onChange={() => setMode('custom')}
          />
          <span>Custom executable path</span>
        </label>
      </div>

      {mode === 'custom' && (
        <div className="settings__inline-actions" style={{ marginTop: 8 }}>
          <input
            type="text"
            className="field__input"
            aria-label={`${title} custom browser path`}
            placeholder="C:\Program Files\...\browser.exe"
            value={customPath}
            onChange={(e) => setCustomPath(e.target.value)}
            style={{ flex: 1 }}
          />
          <Button
            size="sm"
            variant="secondary"
            disabled={saving || !customPath.trim()}
            onClick={() => void saveChoice('custom', browserId, customPath)}
          >
            Save path
          </Button>
        </div>
      )}

      <div className="settings__inline-actions" style={{ marginTop: 8 }}>
        <Button
          size="sm"
          variant="secondary"
          disabled={validating}
          onClick={() => void handleValidate()}
        >
          {validating ? 'Validating…' : 'Validate browser'}
        </Button>
        {validationMsg && (
          <span className="field__hint" role="status">
            {validationMsg}
          </span>
        )}
      </div>
    </div>
  );
}

export function BrowserSettingsSection() {
  const [data, setData] = useState<BrowserInstallationsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const res = await dataService.getBrowserInstallations();
      setData(res);
      setError(null);
    } catch (err) {
      setError(apiErrorMessage(err));
    }
  }

  useEffect(() => {
    void load();
  }, []);

  if (error) {
    return (
      <p className="field__hint" role="status">
        Could not detect installed browsers: {error}
      </p>
    );
  }

  if (!data) {
    return <p className="field__hint">Detecting installed browsers…</p>;
  }

  return (
    <div>
      <p className="field__hint">
        Edge vs Chrome does not change selector behavior — the same selectors drive both.
      </p>
      <PurposeBlock
        title="Browser for scraping"
        scope="scraper"
        settingKey="browser.scraper_choice"
        browsers={data.browsers}
        current={data.scraper_choice}
        onSaved={() => void load()}
      />
      <PurposeBlock
        title="Browser for AI automation"
        scope="ai_automation"
        settingKey="browser.ai_choice"
        browsers={data.browsers}
        current={data.ai_choice}
        onSaved={() => void load()}
      />
    </div>
  );
}
