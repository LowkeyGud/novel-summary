/**
 * Per-novel summary settings (Phase 4, task 4).
 *
 * Output language, length target, the opt-in static glossary (default OFF —
 * the pool of user-written names/spellings) and the opt-in short-chapter
 * batching. The prompt preset itself is NOT per-novel: it is controlled
 * once in Settings → Providers. Everything here applies to the NEXT job; a
 * running job keeps the options it started with.
 */

import { useEffect, useState } from 'react';
import type {
  GlossaryTerm,
  Novel,
  NovelQualitySettings,
  UpdateNovelQualitySettingsRequest,
} from '../../../contracts/entities';
import { Button } from './Button';
import { Checkbox } from './Checkbox';
import { Dialog } from './Dialog';
import { Input } from './Input';
import { Select } from './Select';
import { useToast } from './Toast';
import * as qualityApi from '../lib/qualityApi';
import '../styles/summary-quality.css';

interface Props {
  novel: Novel;
  open: boolean;
  onClose: () => void;
  /** Called after a successful save so the parent can refresh. */
  onSaved?: () => void;
}

const LANGUAGE_OPTIONS = [
  { value: 'en', label: 'English' },
  { value: 'zh', label: 'Chinese (Simplified)' },
  { value: 'ja', label: 'Japanese' },
  { value: 'ko', label: 'Korean' },
  { value: 'es', label: 'Spanish' },
  { value: 'fr', label: 'French' },
  { value: 'de', label: 'German' },
  { value: 'ru', label: 'Russian' },
];

const TERM_TYPES = [
  { value: 'character', label: 'Character' },
  { value: 'place', label: 'Place' },
  { value: 'item', label: 'Item' },
  { value: 'concept', label: 'Concept' },
];

const EMPTY_SETTINGS: NovelQualitySettings = {
  novel_id: 0,
  preset_id: 'standard',
  output_language: 'en',
  summary_length: 'standard',
  glossary_enabled: false,
  batching_enabled: false,
  split_long_chapters: true,
};

export function NovelSummarySettingsDialog({ novel, open, onClose, onSaved }: Props) {
  const { toast } = useToast();
  const [settings, setSettings] = useState<NovelQualitySettings>(EMPTY_SETTINGS);
  const [terms, setTerms] = useState<GlossaryTerm[]>([]);
  const [term, setTerm] = useState('');
  const [definition, setDefinition] = useState('');
  const [termType, setTermType] = useState('character');
  const [glossaryTab, setGlossaryTab] = useState(false);
  const [batchSize, setBatchSize] = useState<number>(() => {
    const raw = localStorage.getItem(`novel_batch_size_${novel.id}`);
    const parsed = raw ? parseInt(raw, 10) : 100;
    return Number.isFinite(parsed) && parsed >= 1 ? parsed : 100;
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setError(null);
    Promise.all([qualityApi.getNovelQuality(novel.id), qualityApi.listGlossary(novel.id)])
      .then(([quality, glossary]) => {
        if (cancelled) return;
        setSettings(quality);
        setTerms(glossary.terms);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [open, novel.id]);

  function patch(next: Partial<NovelQualitySettings>) {
    setSettings((current) => ({ ...current, ...next }));
  }

  async function save() {
    setBusy('save');
    try {
      const body: UpdateNovelQualitySettingsRequest = {
        output_language: settings.output_language,
        summary_length: settings.summary_length,
        glossary_enabled: settings.glossary_enabled,
        batching_enabled: settings.batching_enabled,
        split_long_chapters: settings.split_long_chapters,
      };
      const updated = await qualityApi.updateNovelQuality(novel.id, body);
      setSettings(updated);
      onSaved?.();
      toast({ variant: 'success', title: `Saved summary settings for “${novel.title}”` });
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not save summary settings',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(null);
    }
  }

  async function addTerm() {
    if (!term.trim()) return;
    setBusy('glossary');
    try {
      const saved = await qualityApi.upsertGlossaryTerm(novel.id, {
        term: term.trim(),
        definition: definition.trim() || null,
        term_type: termType,
      });
      setTerms((rows) => {
        const rest = rows.filter((row) => row.term !== saved.term);
        return [...rest, saved].sort((a, b) => a.term.localeCompare(b.term));
      });
      setTerm('');
      setDefinition('');
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not save the glossary term',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(null);
    }
  }

  async function removeTerm(value: string) {
    setBusy('glossary');
    try {
      await qualityApi.deleteGlossaryTerm(novel.id, value);
      setTerms((rows) => rows.filter((row) => row.term !== value));
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not delete the glossary term',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(null);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={`Summary settings — ${novel.title}`}
      description="Language, length and the optional glossary (the prompt preset lives in Settings → Providers). They apply to the next job."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
          <Button variant="primary" onClick={() => void save()} disabled={busy !== null}>
            Save settings
          </Button>
        </>
      }
    >
      {error !== null && <p className="prompt-presets__error">Could not load settings: {error}</p>}
      <div className="quality-form">
        <Select
          label="Output language"
          value={settings.output_language}
          onValueChange={(value) => patch({ output_language: value })}
          options={LANGUAGE_OPTIONS}
        />
        <Input
          label="Batch size (next N chapters)"
          type="number"
          min={1}
          max={1000}
          value={String(batchSize)}
          onChange={(e) => {
            const val = parseInt(e.target.value, 10);
            const clamped = Number.isFinite(val) ? Math.max(1, Math.min(1000, val)) : 100;
            setBatchSize(clamped);
            localStorage.setItem(`novel_batch_size_${novel.id}`, String(clamped));
          }}
        />
      </div>

      <div className="quality-toggles">
        <Checkbox
          label="Use the glossary in prompts"
          checked={settings.glossary_enabled}
          onCheckedChange={(checked) => patch({ glossary_enabled: checked })}
          description="Off by default. Only your glossary terms are added, as a short fixed block."
        />
        <Checkbox
          label="Batch short chapters"
          checked={settings.batching_enabled}
          onCheckedChange={(checked) => patch({ batching_enabled: checked })}
          description="Packs 2-3 short chapters into one message, each clearly delimited."
        />
        <Checkbox
          label="Split very long chapters"
          checked={settings.split_long_chapters}
          onCheckedChange={(checked) => patch({ split_long_chapters: checked })}
          description="Summarizes parts first, then merges them into one chapter summary."
        />
      </div>

      <details
        className="quality-glossary"
        open={glossaryTab}
        onToggle={(event) => setGlossaryTab((event.target as HTMLDetailsElement).open)}
      >
        <summary>
          Static glossary ({terms.filter((row) => row.user_defined).length} terms) — optional
        </summary>
        <p className="field__hint">
          Fix the spelling of names and terms once; when enabled above, every prompt starts with
          this list. Nothing else is shared between chapters.
        </p>
        <ul className="quality-glossary__list">
          {terms
            .filter((row) => row.user_defined)
            .map((row) => (
              <li key={row.id}>
                <span>
                  <strong>{row.term}</strong>
                  {row.term_type ? ` (${row.term_type})` : ''}
                  {row.definition ? ` — ${row.definition}` : ''}
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy !== null}
                  onClick={() => void removeTerm(row.term)}
                >
                  Remove
                </Button>
              </li>
            ))}
          {terms.filter((row) => row.user_defined).length === 0 && (
            <li className="field__hint">No glossary terms yet.</li>
          )}
        </ul>
        <div className="quality-glossary__add">
          <Input label="Term" value={term} onChange={(event) => setTerm(event.target.value)} />
          <Input
            label="Definition (optional)"
            value={definition}
            onChange={(event) => setDefinition(event.target.value)}
          />
          <Select label="Type" value={termType} onValueChange={setTermType} options={TERM_TYPES} />
          <Button onClick={() => void addTerm()} disabled={busy !== null || !term.trim()}>
            Add term
          </Button>
        </div>
      </details>
    </Dialog>
  );
}
