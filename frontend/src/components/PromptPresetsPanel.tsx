import { useCallback, useEffect, useState } from 'react';
import {
  createCustomPreset,
  deleteCustomPreset,
  listCustomPresets,
  updateCustomPreset,
  type CustomPreset,
} from '../lib/qualityApi';
import { Button } from './ui';
import { Input } from './Input';
import { Select } from './Select';
import { useToast } from './Toast';
import '../styles/summary-quality.css';

export function PromptPresetsPanel() {
  const { toast } = useToast();
  const [presets, setPresets] = useState<CustomPreset[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [isCreating, setIsCreating] = useState(false);
  const [name, setName] = useState('');
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState<'save' | 'delete' | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (preferId?: string) => {
    try {
      setError(null);
      const rows = await listCustomPresets();
      setPresets(rows);
      const pick = rows.find((r) => r.id === preferId) ?? rows[0];
      if (pick) {
        setSelectedId(pick.id);
        setName(pick.name);
        setPrompt(pick.template);
        setIsCreating(false);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function selectPreset(id: string) {
    const found = presets.find((r) => r.id === id);
    if (!found) return;
    setSelectedId(found.id);
    setName(found.name);
    setPrompt(found.template);
    setIsCreating(false);
  }

  function startNew() {
    setIsCreating(true);
    setSelectedId('');
    setName('');
    setPrompt('');
  }

  async function save() {
    const trimmedName = name.trim();
    const trimmedPrompt = prompt.trim();
    if (!trimmedName || !trimmedPrompt) {
      toast({
        variant: 'error',
        title: 'Both fields required',
        description: 'Enter a preset name and a prompt.',
      });
      return;
    }
    setBusy('save');
    try {
      if (isCreating || !selectedId) {
        const created = await createCustomPreset({ name: trimmedName, template: trimmedPrompt });
        toast({ variant: 'success', title: 'Preset created' });
        await load(created.id);
      } else {
        const updated = await updateCustomPreset(selectedId, {
          name: trimmedName,
          template: trimmedPrompt,
        });
        toast({ variant: 'success', title: 'Preset saved' });
        await load(updated.id);
      }
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not save preset',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(null);
    }
  }

  async function remove() {
    if (!selectedId || isCreating) return;
    setBusy('delete');
    try {
      await deleteCustomPreset(selectedId);
      toast({ variant: 'success', title: 'Preset deleted' });
      await load();
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not delete preset',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(null);
    }
  }

  if (error !== null && presets.length === 0) {
    return <p className="prompt-presets__error">Could not load presets: {error}</p>;
  }

  const selected = presets.find((r) => r.id === selectedId);
  const canSave = name.trim().length > 0 && prompt.trim().length > 0 && busy === null;

  return (
    <div className="prompt-presets">
      <div className="prompt-presets__row">
        <Select
          label="Preset"
          value={selectedId}
          onValueChange={selectPreset}
          disabled={presets.length === 0}
          options={presets.map((row) => ({
            value: row.id,
            label: row.name,
          }))}
        />
        <Button onClick={startNew} disabled={busy !== null}>
          + New preset
        </Button>
        <Button variant="primary" onClick={() => void save()} disabled={!canSave}>
          {isCreating ? 'Create preset' : 'Save preset'}
        </Button>
        {!isCreating && selected && !selected.is_builtin && (
          <Button variant="ghost" onClick={() => void remove()} disabled={busy !== null}>
            Delete
          </Button>
        )}
      </div>

      <Input
        label="Preset name"
        value={name}
        onChange={(e: React.ChangeEvent<HTMLInputElement>) => setName(e.target.value)}
        placeholder="e.g. Concise bullet list"
      />

      <textarea
        className="prompt-presets__editor"
        aria-label="Prompt"
        rows={6}
        value={prompt}
        onChange={(e) => setPrompt(e.target.value)}
        placeholder="Enter the prompt to send to the AI provider..."
        spellCheck={false}
      />
    </div>
  );
}
