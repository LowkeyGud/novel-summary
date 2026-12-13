import { useEffect, useMemo, useRef, useState } from 'react';
import type {
  Chapter,
  NovelWithProgress,
  OutputMode,
  ProviderHealthRecord,
  ProviderPreset,
} from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { formatLaneSplit } from '../lib/laneSplit';
import { useEffectivePromptPreset } from '../lib/trackABridge';
import { Button, ButtonGroup, Checkbox, Chip, SegmentedControl } from './ui';
import { Dialog } from './Dialog';
import { Input } from './Input';
import { useToast } from './Toast';

export interface CreateJobDialogProps {
  novel: NovelWithProgress;
  /** Chapter rows for the novel (may be empty for a freshly added novel). */
  chapters: Chapter[];
  open: boolean;
  onClose: () => void;
  /** Called after dataService.createJob succeeds (parent toasts + navigates). */
  onCreated: () => void;
  /** Optional navigation callback to open Settings > Providers/Jobs. */
  onOpenSettings?: (section?: string) => void;
}

const OUTPUT_MODES: Array<{ value: OutputMode; label: string }> = [
  { value: 'SUMMARY', label: 'Summary' },
  { value: 'ORIGINAL', label: 'Original' },
  { value: 'BOTH', label: 'Both' },
];

const DEFAULT_LANES = 3;
const MAX_LANES = 50;
const NOMINAL_CH_PER_MIN = 2.8;

interface NovelJobPrefs {
  start?: number;
  end?: number;
  outputMode?: OutputMode;
}

function readNovelPrefs(novelId: number): NovelJobPrefs {
  try {
    const raw = window.localStorage.getItem(`ns.createJob.novel.${novelId}`);
    if (!raw) return {};
    return JSON.parse(raw) as NovelJobPrefs;
  } catch {
    return {};
  }
}

function writeNovelPrefs(novelId: number, prefs: NovelJobPrefs): void {
  try {
    window.localStorage.setItem(`ns.createJob.novel.${novelId}`, JSON.stringify(prefs));
  } catch {
    // Best-effort persistence
  }
}

function parseGlobalLanes(value: string | undefined): number {
  if (value === undefined) return DEFAULT_LANES;
  try {
    const parsed: unknown = JSON.parse(value);
    const num = typeof parsed === 'number' ? parsed : Number(parsed);
    if (Number.isFinite(num)) {
      return Math.min(MAX_LANES, Math.max(1, Math.round(num)));
    }
  } catch {
    const num = Number(value);
    if (Number.isFinite(num)) {
      return Math.min(MAX_LANES, Math.max(1, Math.round(num)));
    }
  }
  return DEFAULT_LANES;
}

function defaultStartIndex(chapters: Chapter[]): number {
  const ordered = [...chapters].sort((a, b) => a.chapter_index - b.chapter_index);
  const pendingSummary = ordered.find((c) => c.summary_status === 'PENDING');
  if (pendingSummary) return pendingSummary.chapter_index;
  const pendingScrape = ordered.find((c) => c.scrape_status === 'PENDING');
  if (pendingScrape) return pendingScrape.chapter_index;
  return 1;
}

function formatFinishTime(minutesFromNow: number): string {
  const d = new Date(Date.now() + minutesFromNow * 60_000);
  return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

function formatWordCount(words: number): string {
  if (words >= 1000) {
    const k = words / 1000;
    return `~${k >= 10 ? Math.round(k) : k.toFixed(1)}k words`;
  }
  return `~${words.toLocaleString()} words`;
}

export function CreateJobDialog({
  novel,
  chapters,
  open,
  onClose,
  onCreated,
  onOpenSettings,
}: CreateJobDialogProps) {
  const { toast } = useToast();
  const prevOpenRef = useRef(false);
  const prevNovelIdRef = useRef<number | null>(null);

  const [start, setStart] = useState(1);
  const [end, setEnd] = useState(1);
  const [startInput, setStartInput] = useState('1');
  const [endInput, setEndInput] = useState('1');
  const [onlyUnsummarized, setOnlyUnsummarized] = useState(false);
  const [outputMode, setOutputMode] = useState<OutputMode>('SUMMARY');
  const [globalLanes, setGlobalLanes] = useState(DEFAULT_LANES);
  const [providerHealth, setProviderHealth] = useState<ProviderHealthRecord | null>(null);
  // Per-job multi-provider override: selected provider ids (in selection
  // order) + TOTAL tab count split across them. Defaults come from
  // Settings (applied preset / global lanes) on open.
  const [providerPresets, setProviderPresets] = useState<ProviderPreset[]>([]);
  const [providerHealthRecords, setProviderHealthRecords] = useState<ProviderHealthRecord[]>([]);
  const [selectedProviderIds, setSelectedProviderIds] = useState<string[]>([]);
  const [jobLanes, setJobLanes] = useState(DEFAULT_LANES);
  const tabsEditedRef = useRef(false);
  const activeProviderIdRef = useRef<string | null>(null);
  const presetsRef = useRef<ProviderPreset[]>([]);
  const [startImmediately, setStartImmediately] = useState(true);
  const promptPresetLabel = useEffectivePromptPreset(open);
  const [submitting, setSubmitting] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [pendingOpenSettings, setPendingOpenSettings] = useState(false);

  const maxChapter = useMemo(() => {
    if (chapters.length > 0) {
      return Math.max(...chapters.map((c) => c.chapter_index));
    }
    return Math.max(novel.total_chapters, 1);
  }, [chapters, novel.total_chapters]);

  // Initialize only when opening or switching novels while open
  useEffect(() => {
    const justOpened = open && !prevOpenRef.current;
    const novelChangedWhileOpen = open && prevNovelIdRef.current !== novel.id;
    prevOpenRef.current = open;
    prevNovelIdRef.current = novel.id;

    if (!justOpened && !novelChangedWhileOpen) return;

    setDirty(false);
    setConfirmDiscard(false);
    setPendingOpenSettings(false);
    // Provider/tabs defaults repopulate from Settings fetches below.
    setSelectedProviderIds([]);
    setJobLanes(DEFAULT_LANES);
    tabsEditedRef.current = false;

    const prefs = readNovelPrefs(novel.id);
    const startDefault = prefs.start ?? Math.min(Math.max(defaultStartIndex(chapters), 1), maxChapter);
    const clampedStart = Math.min(Math.max(startDefault, 1), maxChapter);
    const endDefault = prefs.end ?? maxChapter;
    const clampedEnd = Math.min(Math.max(endDefault, clampedStart), maxChapter);

    setStart(clampedStart);
    setEnd(clampedEnd);
    setStartInput(String(clampedStart));
    setEndInput(String(clampedEnd));
    setOutputMode(prefs.outputMode ?? (chapters.length === 0 ? 'ORIGINAL' : 'SUMMARY'));
  }, [open, novel.id, chapters, maxChapter]);

  // Fetch saved settings (single source for lanes) + active provider readiness.
  useEffect(() => {
    if (!open) return;
    let cancelled = false;

    if (typeof dataService.getSettings === 'function') {
      dataService
        .getSettings()
        .then((res) => {
          if (cancelled) return;
          const row = res.settings.find((s) => s.key === 'summarizer.parallel_lanes');
          const lanes = parseGlobalLanes(row?.value);
          setGlobalLanes(lanes);
          // The dialog's total-tabs control defaults to the global
          // setting unless the user already edited it this open.
          if (!tabsEditedRef.current) setJobLanes(lanes);
        })
        .catch(() => {
          // Non-fatal: fall back to the documented default.
        });
    }

    dataService
      .getSummarizerHealth()
      .then((res) => {
        if (cancelled) return;
        activeProviderIdRef.current = res.active_provider_id ?? null;
        setProviderHealthRecords(res.providers ?? []);
        const match =
          (res.active_provider_id
            ? res.providers.find((p) => p.provider_id === res.active_provider_id)
            : undefined) ??
          res.providers[0] ??
          null;
        setProviderHealth(match);
        // Default selection = active provider, once presets are known.
        if (res.active_provider_id && presetsRef.current.length > 0) {
          const activeId = res.active_provider_id;
          setSelectedProviderIds((prev) =>
            prev.length > 0
              ? prev.filter((id) => presetsRef.current.some((p) => p.id === id))
              : presetsRef.current.some((p) => p.id === activeId)
                ? [activeId]
                : prev,
          );
        }
      })
      .catch(() => {
        // Non-fatal
      });

    if (typeof dataService.listProviderPresets === 'function') {
      dataService
        .listProviderPresets()
        .then((res) => {
          if (cancelled) return;
          const presets = res.presets ?? [];
          presetsRef.current = presets;
          setProviderPresets(presets);
          const fallbackId =
            res.applied_id ?? activeProviderIdRef.current ?? undefined;
          setSelectedProviderIds((prev) => {
            const kept = prev.filter((id) => presets.some((p) => p.id === id));
            if (kept.length > 0) return kept;
            return fallbackId && presets.some((p) => p.id === fallbackId)
              ? [fallbackId]
              : prev;
          });
        })
        .catch(() => {
          // Non-fatal: section explains the job will use Settings provider.
        });
    }

    return () => {
      cancelled = true;
    };
  }, [open]);

  const parsedStart = startInput.trim() === '' ? Number.NaN : Number.parseInt(startInput, 10);
  const parsedEnd = endInput.trim() === '' ? Number.NaN : Number.parseInt(endInput, 10);

  const selectedChapters = useMemo(() => {
    if (Number.isNaN(parsedStart) || Number.isNaN(parsedEnd)) return [];
    const inRange = chapters.filter(
      (c) => c.chapter_index >= parsedStart && c.chapter_index <= parsedEnd,
    );
    if (onlyUnsummarized) {
      return inRange.filter((c) => c.summary_status !== 'SUMMARIZED');
    }
    return inRange;
  }, [chapters, parsedStart, parsedEnd, onlyUnsummarized]);

  const chapterCount = useMemo(() => {
    if (Number.isNaN(parsedStart) || Number.isNaN(parsedEnd) || parsedEnd < parsedStart) return 0;
    if (chapters.length === 0) return Math.max(0, parsedEnd - parsedStart + 1);
    return selectedChapters.length;
  }, [chapters.length, selectedChapters.length, parsedEnd, parsedStart]);

  const alreadySummarizedCount = useMemo(() => {
    if (Number.isNaN(parsedStart) || Number.isNaN(parsedEnd)) return 0;
    return chapters.filter(
      (c) =>
        c.chapter_index >= parsedStart &&
        c.chapter_index <= parsedEnd &&
        c.summary_status === 'SUMMARIZED',
    ).length;
  }, [chapters, parsedStart, parsedEnd]);

  const estimatedWords = useMemo(() => {
    if (selectedChapters.length === 0) return chapterCount * 2200;
    return selectedChapters.reduce((acc, c) => acc + (c.word_count ?? 2200), 0);
  }, [selectedChapters, chapterCount]);

  const etaRange = useMemo(() => {
    if (chapterCount <= 0) return { minMins: 0, maxMins: 0, finishLabel: '—' };
    const effectiveRate = Math.max(0.5, NOMINAL_CH_PER_MIN * (globalLanes / 4));
    const baseMins = Math.ceil(chapterCount / effectiveRate);
    const minMins = Math.max(1, Math.round(baseMins * 0.85));
    const maxMins = Math.max(minMins + 1, Math.round(baseMins * 1.25));
    return {
      minMins,
      maxMins,
      finishLabel: formatFinishTime(Math.round((minMins + maxMins) / 2)),
    };
  }, [chapterCount, globalLanes]);

  // Selected presets in selection order (ids whose preset vanished drop out).
  const selectedPresets = useMemo(() => {
    const byId = new Map(providerPresets.map((p) => [p.id, p]));
    return selectedProviderIds
      .map((id) => byId.get(id))
      .filter((p): p is ProviderPreset => p !== undefined);
  }, [providerPresets, selectedProviderIds]);

  const splitPreview = useMemo(
    () => formatLaneSplit(jobLanes, selectedPresets.map((p) => ({ id: p.id, name: p.name }))),
    [jobLanes, selectedPresets],
  );

  const providersExceedTabs = selectedPresets.length > jobLanes;

  const selectedHealth = useMemo(() => {
    const firstId = selectedProviderIds[0];
    return (
      (firstId
        ? providerHealthRecords.find((r) => r.provider_id === firstId)
        : undefined) ??
      providerHealth ??
      null
    );
  }, [selectedProviderIds, providerHealthRecords, providerHealth]);

  // Field-level validation
  const startError = useMemo(() => {
    if (startInput.trim() === '' || Number.isNaN(parsedStart)) {
      return 'Enter a start chapter.';
    }
    if (parsedStart < 1 || parsedStart > maxChapter) {
      return `Must be between 1 and ${maxChapter}.`;
    }
    return null;
  }, [startInput, parsedStart, maxChapter]);

  const endError = useMemo(() => {
    if (endInput.trim() === '' || Number.isNaN(parsedEnd)) {
      return 'Enter an end chapter.';
    }
    if (parsedEnd < 1 || parsedEnd > maxChapter) {
      return `Must be between 1 and ${maxChapter}.`;
    }
    if (!startError && parsedEnd < parsedStart) {
      return 'End chapter must be greater than or equal to start chapter.';
    }
    return null;
  }, [endInput, parsedEnd, maxChapter, startError, parsedStart]);

  const rangeError = useMemo(() => {
    if (startError || endError) return null;
    if (chapterCount === 0) {
      return 'No chapters match this selection (all chapters in range are already summarized).';
    }
    return null;
  }, [startError, endError, chapterCount]);

  const providersError =
    outputMode !== 'ORIGINAL' && providerPresets.length > 0 && selectedProviderIds.length === 0
      ? 'Select at least one provider.'
      : null;

  const valid = !startError && !endError && !rangeError && !providersError;

  function applyRange(nextStart: number, nextEnd: number) {
    const clampedStart = Math.min(Math.max(nextStart, 1), maxChapter);
    const clampedEnd = Math.min(Math.max(nextEnd, clampedStart), maxChapter);
    setDirty(true);
    setStart(clampedStart);
    setEnd(clampedEnd);
    setStartInput(String(clampedStart));
    setEndInput(String(clampedEnd));
  }

  function handleStartChange(raw: string) {
    setDirty(true);
    setStartInput(raw);
    const num = Number.parseInt(raw, 10);
    if (!Number.isNaN(num) && num >= 1 && num <= maxChapter) {
      setStart(num);
    }
  }

  function handleEndChange(raw: string) {
    setDirty(true);
    setEndInput(raw);
    const num = Number.parseInt(raw, 10);
    if (!Number.isNaN(num) && num >= 1 && num <= maxChapter) {
      setEnd(num);
    }
  }

  function handleStartBlur() {
    if (startInput.trim() === '' || Number.isNaN(parsedStart)) {
      setStartInput(String(start));
      return;
    }
    const clamped = Math.min(Math.max(parsedStart, 1), maxChapter);
    setStart(clamped);
    setStartInput(String(clamped));
  }

  function handleEndBlur() {
    if (endInput.trim() === '' || Number.isNaN(parsedEnd)) {
      setEndInput(String(end));
      return;
    }
    const clamped = Math.min(Math.max(parsedEnd, 1), maxChapter);
    setEnd(clamped);
    setEndInput(String(clamped));
  }

  function handleToggleProvider(presetId: string, checked: boolean) {
    setDirty(true);
    setSelectedProviderIds((prev) => {
      if (checked) {
        return prev.includes(presetId) ? prev : [...prev, presetId];
      }
      return prev.filter((id) => id !== presetId);
    });
  }

  function handleJobLanesChange(raw: number) {
    setDirty(true);
    tabsEditedRef.current = true;
    if (Number.isNaN(raw)) return;
    setJobLanes(Math.min(MAX_LANES, Math.max(1, Math.round(raw))));
  }

  function handleRequestClose() {
    if (dirty && !confirmDiscard) {
      setPendingOpenSettings(false);
      setConfirmDiscard(true);
      return;
    }
    onClose();
  }

  function handleOpenSettingsClick() {
    if (dirty && !confirmDiscard) {
      setPendingOpenSettings(true);
      setConfirmDiscard(true);
      return;
    }
    onClose();
    onOpenSettings?.('providers');
  }

  function handleConfirmDiscard() {
    const goSettings = pendingOpenSettings;
    setConfirmDiscard(false);
    setPendingOpenSettings(false);
    onClose();
    if (goSettings) {
      onOpenSettings?.('providers');
    }
  }

  async function handleSubmit(startNow: boolean) {
    if (!valid || submitting) return;
    setSubmitting(true);
    try {
      const submitStart = Number.isNaN(parsedStart) ? start : parsedStart;
      const submitEnd = Number.isNaN(parsedEnd) ? end : parsedEnd;

      writeNovelPrefs(novel.id, {
        start: submitStart,
        end: submitEnd,
        outputMode,
      });

      const useProviderOverride =
        outputMode !== 'ORIGINAL' && selectedPresets.length > 0;
      await dataService.createJob({
        novel_id: novel.id,
        start_chapter_index: submitStart,
        end_chapter_index: submitEnd,
        output_mode: outputMode,
        ...(useProviderOverride
          ? {
              provider_ids: selectedPresets.map((p) => p.id),
              lanes: jobLanes,
            }
          : {}),
      });

      toast({
        variant: 'success',
        title: startNow ? 'Job created and started' : 'Job added to queue',
        description: `${chapterCount} chapters queued using your saved settings.`,
      });
      onCreated();
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: `Could not create job for ${novel.title}`,
        description: apiErrorMessage(err),
      });
    } finally {
      setSubmitting(false);
    }
  }

  const doctorVariant = (
    status: string | null | undefined,
  ): 'success' | 'warning' | 'danger' | 'neutral' =>
    status === 'ok' ? 'success' : status === 'degraded' ? 'warning' : status ? 'danger' : 'neutral';
  const doctorLabel = (status: string | null | undefined) =>
    status === 'ok'
      ? 'Ready'
      : status === 'degraded'
        ? 'Needs check'
        : status
          ? 'Blocked'
          : 'Unchecked';

  const readinessVariant = doctorVariant(selectedHealth?.last_doctor_status);
  const readinessLabel = doctorLabel(selectedHealth?.last_doctor_status);

  const hasChapters = chapters.length > 0;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) handleRequestClose();
      }}
      title="Create job"
      description={novel.title}
      className="create-job-dialog"
      footer={
        confirmDiscard ? (
          <div className="create-job-discard">
            <span className="text-muted">Discard your changes to this job?</span>
            <ButtonGroup>
              <Button
                variant="ghost"
                onClick={() => {
                  setConfirmDiscard(false);
                  setPendingOpenSettings(false);
                }}
              >
                Keep editing
              </Button>
              <Button variant="danger" onClick={handleConfirmDiscard}>
                Discard
              </Button>
            </ButtonGroup>
          </div>
        ) : (
          <div className="create-job-footer">
            <div className="create-job-footer__top">
              <span className="text-muted create-job-footer__hint">
                Style comes from Settings. Providers and tabs above override it for this job.
              </span>
            </div>
            <div className="create-job-footer__actions">
              <ButtonGroup>
                <Button variant="ghost" onClick={handleRequestClose}>
                  Cancel
                </Button>
                <Button
                  variant="secondary"
                  disabled={!valid || submitting}
                  onClick={() => {
                    setStartImmediately(false);
                    void handleSubmit(false);
                  }}
                >
                  Add to queue
                </Button>
                <Button
                  variant="primary"
                  disabled={!valid || submitting}
                  onClick={() => {
                    setStartImmediately(true);
                    void handleSubmit(true);
                  }}
                >
                  {submitting && startImmediately ? 'Starting…' : 'Create and start'}
                </Button>
              </ButtonGroup>
            </div>
          </div>
        )
      }
    >
      <div
        className="create-job-body"
        onKeyDown={(e) => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && valid && !submitting) {
            e.preventDefault();
            void handleSubmit(true);
          }
        }}
      >
        {/* 1. Chapters */}
        <section className="create-job-section" aria-label="Chapters">
          <div className="create-job-section__head">
            <h3>Chapters</h3>
            <span className="create-job-scope">
              <strong>{chapterCount}</strong> {chapterCount === 1 ? 'chapter' : 'chapters'} ·{' '}
              {formatWordCount(estimatedWords)}
              {alreadySummarizedCount > 0 && !onlyUnsummarized
                ? ` (${alreadySummarizedCount} already summarized)`
                : ''}
            </span>
          </div>

          <div className="create-job-chapters-row">
            <Input
              label="Start chapter"
              type="number"
              min={1}
              max={hasChapters ? maxChapter : undefined}
              value={startInput}
              onChange={(e) => handleStartChange(e.target.value)}
              onBlur={handleStartBlur}
              error={startError}
            />
            <Input
              label="End chapter"
              type="number"
              min={1}
              max={hasChapters ? maxChapter : undefined}
              value={endInput}
              onChange={(e) => handleEndChange(e.target.value)}
              onBlur={handleEndBlur}
              error={endError}
            />
          </div>

          {rangeError && (
            <span className="field__error" role="alert">
              {rangeError}
            </span>
          )}

          {hasChapters && (
            <div className="create-job-pills">
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  const nextStart = defaultStartIndex(chapters);
                  applyRange(nextStart, Math.max(nextStart, end));
                }}
              >
                From first unread
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => applyRange(start, start + 9)}
              >
                Next 10
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => applyRange(start, start + 24)}
              >
                Next 25
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => applyRange(start, maxChapter)}
              >
                All remaining
              </Button>
            </div>
          )}

          <Checkbox
            checked={onlyUnsummarized}
            onCheckedChange={(checked) => {
              setDirty(true);
              setOnlyUnsummarized(checked === true);
            }}
            label="Only unsummarized"
          />
        </section>

        {/* 2. Output mode */}
        <section className="create-job-section" aria-label="Output mode">
          <h3>Output mode</h3>
          <SegmentedControl
            aria-label="Output mode"
            value={outputMode}
            onChange={(v) => {
              setDirty(true);
              setOutputMode(v as OutputMode);
            }}
            options={OUTPUT_MODES}
          />
        </section>

        {/* 3. Providers + total tabs (per-job override; SUMMARY/BOTH only) */}
        {outputMode !== 'ORIGINAL' && (
          <section className="create-job-section" aria-label="Providers and tabs">
            <div className="create-job-section__head">
              <h3>Providers</h3>
              <span className="create-job-scope">Tabs split across selected providers</span>
            </div>

            {providerPresets.length === 0 ? (
              <p className="text-muted">
                Provider list unavailable — this job will use your Settings provider.
              </p>
            ) : (
              <div className="create-job-providers">
                {providerPresets.map((preset) => {
                  const checked = selectedProviderIds.includes(preset.id);
                  const record = providerHealthRecords.find(
                    (r) => r.provider_id === preset.id,
                  );
                  return (
                    <div key={preset.id} className="create-job-provider-row">
                      <Checkbox
                        checked={checked}
                        disabled={!checked && selectedProviderIds.length >= 5}
                        aria-label={preset.name}
                        label={preset.name}
                        onCheckedChange={(next) => {
                          handleToggleProvider(preset.id, next === true);
                        }}
                      />
                      {record && (
                        <Chip variant={doctorVariant(record.last_doctor_status)}>
                          {doctorLabel(record.last_doctor_status)}
                        </Chip>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {providersError && (
              <span className="field__error" role="alert">
                {providersError}
              </span>
            )}

            <div className="create-job-lanes">
              <div className="create-job-lanes__inputs">
                <Input
                  label="Concurrent tabs (total)"
                  type="number"
                  min={1}
                  max={MAX_LANES}
                  value={String(jobLanes)}
                  onChange={(e) => handleJobLanesChange(Number.parseInt(e.target.value, 10))}
                />
                <div className="create-job-lanes__row">
                  <input
                    type="range"
                    min={1}
                    max={MAX_LANES}
                    value={jobLanes}
                    aria-label="Concurrent tabs slider"
                    onChange={(e) => handleJobLanesChange(Number.parseInt(e.target.value, 10))}
                  />
                </div>
              </div>
            </div>

            {splitPreview && (
              <p className="text-muted create-job-split-preview">
                {jobLanes} tabs: {splitPreview}
              </p>
            )}
            {providersExceedTabs && (
              <span className="field__error" role="alert">
                More providers than tabs — only the first {jobLanes} selected will run.
              </span>
            )}
            <p className="text-muted create-job-split-preview">
              Chapters are claimed dynamically; providers with different prompt presets will mix
              styles.
            </p>
          </section>
        )}

        {/* 4. Read-only Job Summary Bar */}
        <section className="create-job-summary-bar" aria-label="Job summary">
          <div className="create-job-summary-bar__row">
            <span className="create-job-summary-bar__config">
              {outputMode === 'ORIGINAL'
                ? 'Original · no AI providers'
                : `Summary · ${jobLanes} tabs` +
                  (selectedPresets.length > 0
                    ? ` · ${selectedPresets.map((p) => p.name).join(', ')}`
                    : ` · ${globalLanes} tabs from Settings`)}
            </span>
            <div className="create-job-summary-bar__status">
              <Chip variant={readinessVariant}>{readinessLabel}</Chip>
              {readinessVariant !== 'success' && onOpenSettings && (
                <Button size="sm" variant="ghost" onClick={handleOpenSettingsClick}>
                  Fix in Settings
                </Button>
              )}
            </div>
          </div>
          <div className="create-job-summary-bar__meta">
            <span>
              {chapterCount} {chapterCount === 1 ? 'chapter' : 'chapters'}
            </span>
            <span>·</span>
            <span>
              {chapterCount > 0
                ? `Est. ${etaRange.minMins}–${etaRange.maxMins} min (finishes ~${etaRange.finishLabel})`
                : 'No chapters selected'}
            </span>
            {promptPresetLabel !== null && (
              <>
                <span>·</span>
                <span>Prompt: {promptPresetLabel}</span>
              </>
            )}
          </div>
        </section>
      </div>
    </Dialog>
  );
}
