/**
 * ProviderPresetsPanel — switch the summarizer between provider presets
 * (reader v4, item 10): the built-in ChatGPT, Duck.ai and Google Gemini
 * presets, plus the user's own snapshots.
 *
 * A preset is only STORAGE: applying one writes `summarizer.provider` (the one
 * row the engine has always read) and records provenance in
 * `summarizer.provider_id`. So applying a preset can never change how a job
 * runs beyond the selector config it loads, and the panel never has to touch
 * the job pipeline.
 *
 * Duck.ai and Google Gemini ship unverified (`verified: false`): their DOM is
 * client-rendered and the response-container selector is a best guess. The
 * badge says so and the copy points at the selector doctor — blocking the
 * button would be worse than an honest warning.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import type { ChangeEvent } from 'react';
import type { ProviderPreset } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { Button } from './Button';
import { Dialog } from './Dialog';
import { Input } from './Input';
import { Select } from './Select';
import { useToast } from './Toast';
import {
  getProviderPreset,
  listCustomPresets,
  setProviderPreset,
  type CustomPreset,
} from '../lib/qualityApi';

export interface ProviderPresetsPanelProps {
  /** Called after an apply/save/delete/import so the parent re-reads settings. */
  onApplied: () => void;
  /** Optional callback sharing the latest preset list with the parent view. */
  onPresetsLoaded?: (presets: ProviderPreset[]) => void;
}

const PRESET_ID_HINT = 'lowercase letters, digits and dashes';

export function ProviderPresetsPanel({ onApplied, onPresetsLoaded }: ProviderPresetsPanelProps) {
  const { toast } = useToast();
  const [presets, setPresets] = useState<ProviderPreset[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const [newId, setNewId] = useState('');
  const [newName, setNewName] = useState('');
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [dupSource, setDupSource] = useState<ProviderPreset | null>(null);
  const [dupId, setDupId] = useState('');
  const [dupName, setDupName] = useState('');
  const [dupSaving, setDupSaving] = useState(false);
  const [dupError, setDupError] = useState<string | null>(null);
  const importInputRef = useRef<HTMLInputElement | null>(null);
  const [promptPresets, setPromptPresets] = useState<CustomPreset[]>([]);
  const [providerPromptMap, setProviderPromptMap] = useState<Record<string, string>>({});
  const [savingPromptId, setSavingPromptId] = useState<string | null>(null);
  const [mappingError, setMappingError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [res, customRows] = await Promise.all([
        dataService.listProviderPresets(),
        listCustomPresets().catch(() => [] as CustomPreset[]),
      ]);
      setPresets(res.presets);
      setPromptPresets(customRows);
      onPresetsLoaded?.(res.presets);
      setError(null);

      const mappings = await Promise.allSettled(
        res.presets.map(async (p) => [p.id, (await getProviderPreset(p.id)).preset_id ?? ''] as const),
      );
      const nextMap: Record<string, string> = {};
      let failedCount = 0;
      for (const m of mappings) {
        if (m.status === 'fulfilled') {
          nextMap[m.value[0]] = m.value[1];
        } else {
          failedCount += 1;
        }
      }
      setProviderPromptMap(nextMap);
      // A failed mapping fetch must not masquerade as "Use global default".
      setMappingError(
        failedCount > 0
          ? `Could not load the prompt-preset assignment for ${failedCount} provider(s) — shown as unassigned. Reopen Providers to retry.`
          : null,
      );
    } catch (err: unknown) {
      setError(apiErrorMessage(err));
    }
  }, [onPresetsLoaded]);

  async function handlePromptPresetChange(providerId: string, nextPresetId: string) {
    const prev = providerPromptMap[providerId] ?? '';
    setProviderPromptMap((cur) => ({ ...cur, [providerId]: nextPresetId }));
    setSavingPromptId(providerId);
    try {
      await setProviderPreset(providerId, nextPresetId || null);
      // Verify the write landed — a silent no-op here is exactly the bug
      // where jobs kept using the default prompt.
      const confirmed = await getProviderPreset(providerId);
      if ((confirmed.preset_id ?? null) !== (nextPresetId || null)) {
        throw new Error('The assignment did not persist — please try again.');
      }
      const label = nextPresetId
        ? (promptPresets.find((p) => p.id === nextPresetId)?.name ?? nextPresetId)
        : 'global default';
      toast({
        variant: 'success',
        title: 'Provider prompt preset updated',
        description: `${providerId} will use "${label}"${nextPresetId ? '' : ' (global default)'}.`,
      });
    } catch (err: unknown) {
      setProviderPromptMap((cur) => ({ ...cur, [providerId]: prev }));
      toast({
        variant: 'error',
        title: 'Could not update provider prompt preset',
        description: apiErrorMessage(err),
      });
    } finally {
      setSavingPromptId(null);
    }
  }

  useEffect(() => {
    void load();
  }, [load]);

  async function handleApply(preset: ProviderPreset) {
    if (busyId !== null) return;
    setBusyId(preset.id);
    try {
      await dataService.applyProviderPreset(preset.id);
      toast({
        variant: 'success',
        title: `Using ${preset.name}`,
        description: preset.verified
          ? 'The summarizer provider was switched to this preset.'
          : 'Applied — but this preset still needs a selector-doctor pass before a long job.',
      });
      await load();
      onApplied();
    } catch (err: unknown) {
      toast({ variant: 'error', title: 'Could not apply the preset', description: apiErrorMessage(err) });
    } finally {
      setBusyId(null);
    }
  }

  async function handleSaveCurrent() {
    if (saving) return;
    setSaving(true);
    setFormError(null);
    try {
      const res = await dataService.saveProviderPreset(newId.trim(), newName.trim());
      setPresets(res.presets);
      setSaveOpen(false);
      setNewId('');
      setNewName('');
      toast({ variant: 'success', title: 'Preset saved' });
    } catch (err: unknown) {
      setFormError(apiErrorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(preset: ProviderPreset) {
    if (busyId !== null) return;
    setBusyId(preset.id);
    try {
      const res = await dataService.deleteProviderPreset(preset.id);
      setPresets(res.presets);
      onPresetsLoaded?.(res.presets);
      toast({ variant: 'success', title: `Deleted ${preset.name}` });
      onApplied();
    } catch (err: unknown) {
      toast({ variant: 'error', title: 'Could not delete the preset', description: apiErrorMessage(err) });
    } finally {
      setBusyId(null);
    }
  }

  function openDuplicate(preset: ProviderPreset) {
    setDupSource(preset);
    setDupId(`${preset.id}-copy`.slice(0, 41));
    setDupName(`${preset.name} (Copy)`);
    setDupError(null);
  }

  async function handleDuplicateSubmit() {
    if (!dupSource || dupSaving) return;
    setDupSaving(true);
    setDupError(null);
    try {
      const res = await dataService.duplicateProviderPreset(dupSource.id, {
        id: dupId.trim(),
        name: dupName.trim() || undefined,
      });
      setPresets(res.presets);
      onPresetsLoaded?.(res.presets);
      setDupSource(null);
      toast({ variant: 'success', title: `Duplicated as ${dupId.trim()}` });
      onApplied();
    } catch (err: unknown) {
      setDupError(apiErrorMessage(err));
    } finally {
      setDupSaving(false);
    }
  }

  async function handleExport(preset: ProviderPreset) {
    if (busyId !== null) return;
    setBusyId(preset.id);
    try {
      const payload = await dataService.exportProviderPreset(preset.id);
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
      const href = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = href;
      link.download = `${preset.id}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(href);
      toast({ variant: 'success', title: `Exported ${preset.id}.json` });
    } catch (err: unknown) {
      toast({ variant: 'error', title: 'Could not export the preset', description: apiErrorMessage(err) });
    } finally {
      setBusyId(null);
    }
  }

  async function handleImportFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const text = await file.text();
      const parsed: unknown = JSON.parse(text);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Profile JSON must be an object.');
      }
      const profileObj = parsed as Record<string, unknown>;
      const fallbackId = file.name.replace(/\.json$/i, '').toLowerCase().replace(/[^a-z0-9-]+/g, '-');
      // Ensure the profile has an id field so the backend can determine the preset id.
      const profileWithId: Record<string, unknown> = {
        ...profileObj,
        id: typeof profileObj.id === 'string' && profileObj.id ? profileObj.id : fallbackId,
      };
      const res = await dataService.importProviderPreset({
        profile: profileWithId,
        overwrite: true,
      });
      setPresets(res.presets);
      onPresetsLoaded?.(res.presets);
      toast({ variant: 'success', title: `Imported ${file.name}` });
      onApplied();
    } catch (err: unknown) {
      toast({ variant: 'error', title: 'Could not import preset JSON', description: apiErrorMessage(err) });
    }
  }

  return (
    <div className="presets">
      <div className="presets__head">
        <div>
          <span className="field__label">Quick presets &amp; editable profiles</span>
          <p className="muted presets__hint">
            One click switches the whole provider config. The fields below always show the
            configuration that is actually applied.
          </p>
        </div>
        <div className="presets__head-actions">
          <input
            ref={importInputRef}
            type="file"
            accept=".json,application/json"
            style={{ display: 'none' }}
            onChange={(e) => void handleImportFile(e)}
          />
          <Button
            size="sm"
            variant="secondary"
            onClick={() => importInputRef.current?.click()}
          >
            Import JSON
          </Button>
          <Button size="sm" variant="secondary" onClick={() => setSaveOpen(true)}>
            Save current as preset
          </Button>
        </div>
      </div>

      {mappingError !== null && (
        <p className="field__error" role="alert">
          {mappingError}
        </p>
      )}
      {error !== null && presets === null ? (
        <p className="field__error" role="alert">
          {error}
        </p>
      ) : presets === null ? (
        <p className="muted">Loading presets…</p>
      ) : (
        <ul className="presets__list">
          {presets.map((preset) => (
            <li
              key={preset.id}
              className={`presets__item${preset.applied ? ' presets__item--applied' : ''}`}
            >
              <div className="presets__meta">
                <span className="presets__name">
                  {preset.name}
                  {preset.applied && <span className="badge badge--success">Active</span>}
                  {!preset.verified && (
                    <span className="badge badge--warning">Needs verification</span>
                  )}
                  {preset.builtin && <span className="presets__tag">built-in</span>}
                </span>
                <span className="presets__url muted" title={preset.url}>
                  {preset.url}
                </span>
                {preset.note && <span className="presets__hint muted">{preset.note}</span>}
                {!preset.verified && (
                  <span className="presets__warn">
                    May need selector updates — run Doctor v2 below before trusting a full job to it.
                  </span>
                )}
                <div style={{ marginTop: '0.5rem', maxWidth: '18rem' }}>
                  <Select
                    label="Prompt preset"
                    value={
                      promptPresets.some((p) => p.id === providerPromptMap[preset.id])
                        ? providerPromptMap[preset.id]
                        : ''
                    }
                    onValueChange={(val) => void handlePromptPresetChange(preset.id, val)}
                    disabled={savingPromptId === preset.id}
                    options={[
                      { value: '', label: 'Use global default' },
                      ...promptPresets.map((p) => ({ value: p.id, label: p.name })),
                    ]}
                  />
                  <span className="presets__hint muted">
                    {preset.applied
                      ? 'Active provider — new jobs send this prompt preset.'
                      : 'Applies when this provider is the active one.'}
                  </span>
                </div>
              </div>
              <div className="presets__actions">
                <Button
                  size="sm"
                  variant={preset.applied ? 'ghost' : 'primary'}
                  disabled={preset.applied || busyId !== null}
                  onClick={() => void handleApply(preset)}
                >
                  {preset.applied ? 'Applied' : busyId === preset.id ? 'Applying…' : 'Apply'}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busyId !== null}
                  onClick={() => openDuplicate(preset)}
                >
                  Duplicate
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busyId !== null}
                  onClick={() => void handleExport(preset)}
                >
                  Export JSON
                </Button>
                {!preset.builtin && (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busyId !== null}
                    onClick={() => void handleDelete(preset)}
                  >
                    Delete
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      <Dialog
        open={saveOpen}
        onOpenChange={(open) => {
          if (!saving) setSaveOpen(open);
        }}
        title="Save the current provider as a preset"
        description="Snapshots the URL, selectors and timing currently applied."
        footer={
          <>
            <Button variant="ghost" onClick={() => setSaveOpen(false)} disabled={saving}>
              Cancel
            </Button>
            <Button variant="primary" onClick={() => void handleSaveCurrent()} disabled={saving}>
              {saving ? 'Saving…' : 'Save preset'}
            </Button>
          </>
        }
      >
        <div className="dialog-form">
          <Input
            label="Preset id"
            value={newId}
            placeholder="my-chat"
            onChange={(e) => setNewId(e.target.value)}
          />
          <p className="field__hint muted">{PRESET_ID_HINT}, max 41 characters.</p>
          <Input
            label="Display name"
            value={newName}
            placeholder="My chat provider"
            onChange={(e) => setNewName(e.target.value)}
          />
          {formError !== null && (
            <p className="field__error" role="alert">
              {formError}
            </p>
          )}
        </div>
      </Dialog>

      <Dialog
        open={dupSource !== null}
        onOpenChange={(open) => {
          if (!dupSaving && !open) setDupSource(null);
        }}
        title={dupSource ? `Duplicate "${dupSource.name}"` : 'Duplicate preset'}
        description="Creates an editable copy under your user profiles folder."
        footer={
          <>
            <Button variant="ghost" onClick={() => setDupSource(null)} disabled={dupSaving}>
              Cancel
            </Button>
            <Button variant="primary" onClick={() => void handleDuplicateSubmit()} disabled={dupSaving}>
              {dupSaving ? 'Duplicating…' : 'Duplicate preset'}
            </Button>
          </>
        }
      >
        <div className="dialog-form">
          <Input
            label="New preset id"
            value={dupId}
            placeholder="my-chat-copy"
            onChange={(e) => setDupId(e.target.value)}
          />
          <p className="field__hint muted">{PRESET_ID_HINT}, max 41 characters.</p>
          <Input
            label="Display name"
            value={dupName}
            placeholder="My custom copy"
            onChange={(e) => setDupName(e.target.value)}
          />
          {dupError !== null && (
            <p className="field__error" role="alert">
              {dupError}
            </p>
          )}
        </div>
      </Dialog>
    </div>
  );
}
