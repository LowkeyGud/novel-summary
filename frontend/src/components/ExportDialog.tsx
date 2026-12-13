import { useEffect, useRef, useState } from 'react';
import type {
  ContentMode,
  Export,
  ExportFormat,
  ExportPreviewResponse,
  ExportTask,
  JobWithProgress,
  Setting,
} from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { Button } from './Button';
import { Checkbox } from './Checkbox';
import { Dialog } from './Dialog';
import { Input } from './Input';
import { Select } from './Select';
import { useToast } from './Toast';
import { FolderOpenIcon, ShareIcon } from './icons';

export interface ExportDialogProps {
  job: JobWithProgress;
  open: boolean;
  onClose: () => void;
  /** Optional: fires after an export was created successfully. */
  onExported?: () => void;
}

const FORMAT_OPTIONS: Array<{ value: ExportFormat; label: string }> = [
  { value: 'EPUB', label: 'EPUB (eBook)' },
  { value: 'PDF', label: 'PDF (Document)' },
  { value: 'TXT', label: 'TXT (Plain text)' },
  { value: 'MARKDOWN', label: 'Markdown (.md)' },
  { value: 'HTML', label: 'HTML (Single file)' },
];

const CONTENT_MODE_OPTIONS: Array<{ value: ContentMode; label: string }> = [
  { value: 'SUMMARY', label: 'Summary' },
  { value: 'ORIGINAL', label: 'Original text' },
  { value: 'BOTH', label: 'Both (Summary + Original)' },
];

const TEMPLATE_OPTIONS = [
  { value: 'default', label: 'Default' },
  { value: 'modern', label: 'Modern' },
  { value: 'classic', label: 'Classic' },
  { value: 'minimal', label: 'Minimal' },
];

function settingValue(settings: Setting[], key: string): string | undefined {
  return settings.find((s) => s.key === key)?.value;
}

/** Parse a JSON-encoded string and keep it only when it is an allowed value. */
function parseJsonEnum<T extends string>(value: string | undefined, allowed: T[]): T | null {
  if (value === undefined) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    return typeof parsed === 'string' && (allowed as string[]).includes(parsed)
      ? (parsed as T)
      : null;
  } catch {
    return null;
  }
}

/**
 * Phase 7: Export v2 Dialog.
 *
 * Provides:
 * - Format selection: EPUB, PDF, TXT, MARKDOWN, HTML
 * - Content mode: SUMMARY, ORIGINAL, BOTH
 * - Chapter range: start_chapter_index to end_chapter_index
 * - Annotations toggles: highlights, notes
 * - Formatting options: one chapter per page, template choice
 * - Preview before export with styled HTML rendering
 * - Non-blocking export task execution with progress and cancel
 * - Success view with "Open folder" and "Share" actions
 */
export function ExportDialog({ job, open, onClose, onExported }: ExportDialogProps) {
  const { toast } = useToast();
  const [format, setFormat] = useState<ExportFormat>('EPUB');
  const [contentMode, setContentMode] = useState<ContentMode>('SUMMARY');
  const [startChapter, setStartChapter] = useState<number>(job.start_chapter_index);
  const [endChapter, setEndChapter] = useState<number>(job.end_chapter_index);
  const [includeHighlights, setIncludeHighlights] = useState(false);
  const [includeNotes, setIncludeNotes] = useState(false);
  const [oneChapterPerPage, setOneChapterPerPage] = useState(true);
  const [templateChoice, setTemplateChoice] = useState('default');

  // Preview state
  const [previewMode, setPreviewMode] = useState(false);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewData, setPreviewData] = useState<ExportPreviewResponse | null>(null);

  // Non-blocking task state
  const [activeTask, setActiveTask] = useState<ExportTask | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const pollTimerRef = useRef<number | null>(null);

  const [result, setResult] = useState<Export | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);

  // Clear timers on unmount
  useEffect(() => {
    return () => {
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
      }
    };
  }, []);

  // Seed defaults from settings and job each time the dialog opens.
  useEffect(() => {
    if (!open) return;
    setResult(null);
    setError(null);
    setPreviewMode(false);
    setPreviewData(null);
    setActiveTask(null);
    setStartChapter(job.start_chapter_index);
    setEndChapter(job.end_chapter_index);

    let cancelled = false;
    dataService
      .getSettings()
      .then((res) => {
        if (cancelled) return;
        const storedFormat = parseJsonEnum<ExportFormat>(settingValue(res.settings, 'export.default_format'), [
          'EPUB',
          'PDF',
          'TXT',
          'MARKDOWN',
          'HTML',
        ]);
        if (storedFormat !== null) setFormat(storedFormat);
        const storedMode = parseJsonEnum<ContentMode>(settingValue(res.settings, 'export.default_content_mode'), [
          'SUMMARY',
          'ORIGINAL',
          'BOTH',
        ]);
        if (storedMode !== null) setContentMode(storedMode);
      })
      .catch(() => {
        // Keep defaults
      });

    return () => {
      cancelled = true;
    };
  }, [open, job.id, job.start_chapter_index, job.end_chapter_index]);

  async function handlePreview() {
    setPreviewLoading(true);
    setError(null);
    try {
      const resp = await dataService.previewExport({
        job_id: job.id,
        format,
        content_mode: contentMode,
        start_chapter_index: startChapter,
        end_chapter_index: endChapter,
        sample_chapters: 2,
        include_highlights: includeHighlights,
        include_notes: includeNotes,
        template_choice: templateChoice,
      });
      setPreviewData(resp);
      setPreviewMode(true);
    } catch (err: unknown) {
      const msg = apiErrorMessage(err);
      setError(msg);
      toast({ variant: 'error', title: 'Preview failed', description: msg });
    } finally {
      setPreviewLoading(false);
    }
  }

  async function handleStartExport() {
    setError(null);
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }

    try {
      const resp = await dataService.createExportTask({
        job_id: job.id,
        format,
        content_mode: contentMode,
        start_chapter_index: startChapter,
        end_chapter_index: endChapter,
        include_highlights: includeHighlights,
        include_notes: includeNotes,
        one_chapter_per_page: oneChapterPerPage,
        template_choice: templateChoice,
      });
      const initialTask = resp.task;
      setActiveTask(initialTask);

      if (initialTask.status === 'completed' && initialTask.export) {
        setResult(initialTask.export);
        toast({ variant: 'success', title: 'Export ready' });
        onExported?.();
        return;
      }

      // Start polling
      const taskId = initialTask.id;
      const intervalId = window.setInterval(async () => {
        try {
          const pollResp = await dataService.getExportTask(taskId);
          const task = pollResp.task;
          setActiveTask(task);

          if (task.status === 'completed') {
            window.clearInterval(intervalId);
            pollTimerRef.current = null;
            if (task.export) {
              setResult(task.export);
              toast({ variant: 'success', title: 'Export ready' });
              onExported?.();
            }
          } else if (task.status === 'failed') {
            window.clearInterval(intervalId);
            pollTimerRef.current = null;
            const failureMsg = task.error || 'Export failed';
            setError(failureMsg);
            toast({ variant: 'error', title: 'Export failed', description: failureMsg });
          } else if (task.status === 'cancelled') {
            window.clearInterval(intervalId);
            pollTimerRef.current = null;
            setActiveTask(null);
            toast({ variant: 'info', title: 'Export cancelled' });
          }
        } catch (pollErr: unknown) {
          window.clearInterval(intervalId);
          pollTimerRef.current = null;
          setError(apiErrorMessage(pollErr));
        }
      }, 350);

      pollTimerRef.current = intervalId;
    } catch (err: unknown) {
      const message = apiErrorMessage(err);
      setError(message);
      toast({
        variant: 'error',
        title: `Could not export job #${job.id}`,
        description: message,
      });
    }
  }

  async function handleCancelTask() {
    if (!activeTask || cancelling) return;
    setCancelling(true);
    try {
      const resp = await dataService.cancelExportTask(activeTask.id);
      setActiveTask(resp.task);
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      toast({ variant: 'info', title: 'Export cancelled' });
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not cancel export',
        description: apiErrorMessage(err),
      });
    } finally {
      setCancelling(false);
    }
  }

  async function handleOpenFolder() {
    if (result === null || opening) return;
    setOpening(true);
    try {
      await dataService.openPath(result.file_path);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not open the folder',
        description: apiErrorMessage(err),
      });
    } finally {
      setOpening(false);
    }
  }

  async function handleShare() {
    if (result === null) return;
    if (typeof navigator !== 'undefined' && typeof navigator.share === 'function') {
      try {
        await navigator.share({
          title: job.novel_title ?? 'Novel Summary',
          text: result.file_path,
        });
        toast({ variant: 'success', title: 'Shared successfully' });
        return;
      } catch {
        // Fallback to clipboard if share was dismissed or unsupported
      }
    }
    try {
      await navigator.clipboard.writeText(result.file_path);
      toast({ variant: 'success', title: 'Export path copied to clipboard' });
    } catch {
      toast({ variant: 'info', title: 'Export ready', description: result.file_path });
    }
  }

  const isExporting =
    activeTask !== null &&
    (activeTask.status === 'pending' || activeTask.status === 'processing');

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !isExporting) onClose();
      }}
      title={`Export job #${job.id}`}
      description={`${job.novel_title ?? 'Unknown novel'} · chapters ${job.start_chapter_index}–${job.end_chapter_index}`}
      footer={
        <>
          {previewMode ? (
            <>
              <Button variant="ghost" onClick={() => setPreviewMode(false)}>
                Back to options
              </Button>
              <Button variant="primary" onClick={() => void handleStartExport()}>
                Export now
              </Button>
            </>
          ) : result ? (
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          ) : isExporting ? (
            <Button variant="secondary" disabled={cancelling} onClick={() => void handleCancelTask()}>
              {cancelling ? 'Cancelling…' : 'Cancel export'}
            </Button>
          ) : (
            <>
              <Button variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button
                variant="secondary"
                disabled={previewLoading}
                onClick={() => void handlePreview()}
              >
                {previewLoading ? 'Loading preview…' : 'Preview'}
              </Button>
              <Button variant="primary" onClick={() => void handleStartExport()}>
                Export
              </Button>
            </>
          )}
        </>
      }
    >
      <div className="dialog-form">
        {result !== null ? (
          <div className="export-result" role="status">
            <span>Export ready</span>
            <code title={result.file_path}>{result.file_path}</code>
            <div className="export-result__actions">
              <Button
                size="sm"
                variant="secondary"
                disabled={opening}
                onClick={() => void handleOpenFolder()}
              >
                <FolderOpenIcon size={13} />
                {opening ? 'Opening…' : 'Open folder'}
              </Button>
              <Button size="sm" variant="secondary" onClick={() => void handleShare()}>
                <ShareIcon size={13} />
                Share
              </Button>
            </div>
          </div>
        ) : isExporting && activeTask ? (
          <div className="export-task-progress">
            <div className="export-task-info">
              <span>{activeTask.message || 'Processing export…'}</span>
              <span>{Math.round(activeTask.progress * 100)}%</span>
            </div>
            <div className="export-progress-bar">
              <div
                className="export-progress-bar__fill"
                style={{ width: `${Math.max(5, Math.round(activeTask.progress * 100))}%` }}
              />
            </div>
            <span className="field__hint">
              Export is running in background. You can wait or cancel at any time.
            </span>
          </div>
        ) : previewMode && previewData ? (
          <div className="dialog-form">
            <div className="export-preview-header">
              <span>
                Showing sample of {previewData.sample_chapters} of {previewData.total_chapters} chapters
              </span>
              <span>
                {format} · {contentMode}
              </span>
            </div>
            <div
              className="export-preview-box"
              dangerouslySetInnerHTML={{ __html: previewData.html }}
            />
          </div>
        ) : (
          <>
            <div className="field-row">
              <Select
                label="Format"
                value={format}
                onValueChange={(val) => setFormat(val as ExportFormat)}
                options={FORMAT_OPTIONS}
              />
              <Select
                label="Content mode"
                value={contentMode}
                onValueChange={(val) => setContentMode(val as ContentMode)}
                options={CONTENT_MODE_OPTIONS}
              />
            </div>

            <div className="field-row">
              <Input
                label="Start chapter"
                type="number"
                min={1}
                value={startChapter}
                onChange={(e) => setStartChapter(Math.max(1, Number(e.target.value) || 1))}
              />
              <Input
                label="End chapter"
                type="number"
                min={startChapter}
                value={endChapter}
                onChange={(e) => setEndChapter(Math.max(startChapter, Number(e.target.value) || startChapter))}
              />
            </div>

            <div className="field-row">
              <Select
                label="Template"
                value={templateChoice}
                onValueChange={setTemplateChoice}
                options={TEMPLATE_OPTIONS}
              />
            </div>

            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 'var(--space-2)',
                marginTop: 'var(--space-1)',
              }}
            >
              <Checkbox
                label="Include reader highlights"
                checked={includeHighlights}
                onCheckedChange={setIncludeHighlights}
              />
              <Checkbox
                label="Include reader notes"
                checked={includeNotes}
                onCheckedChange={setIncludeNotes}
              />
              <Checkbox
                label="One chapter per page (page break)"
                checked={oneChapterPerPage}
                onCheckedChange={setOneChapterPerPage}
              />
            </div>

            {error !== null && (
              <span className="field__error" role="alert">
                {error}
              </span>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
}
