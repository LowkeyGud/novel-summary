import { useEffect, useRef, useState } from 'react';
import type {
  AddNovelResponse,
  Novel,
  ScrapeProgressResponse,
  TocEntry,
} from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { ApiError, apiErrorMessage } from '../lib/api';
import { Badge } from './Badge';
import { Button } from './Button';
import { Dialog } from './Dialog';
import { Input } from './Input';
import { useToast } from './Toast';

export interface AddNovelDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Fired after a successful add so the parent refreshes the library list. */
  onAdded: () => void;
  /** "View novel" — parent closes the dialog and opens the novel page. */
  onOpenNovel: (novel: Novel) => void;
  /** "Create job now" — parent closes this dialog and presets CreateJobDialog. */
  onCreateJobNow: (novel: Novel, toc: TocEntry[]) => void;
}

/** TOC entries shown before the "…and N more" line. */
const TOC_PREVIEW_LIMIT = 10;

/** Inline http(s) URL validation; null when valid, error text otherwise. */
function validateNovelUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (trimmed === '') return 'A novel URL is required.';
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return 'Enter a valid URL (including https://).';
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return 'The URL must start with http:// or https://.';
  }
  return null;
}

/**
 * Two-step "Add Novel" dialog:
 *   step 1 — URL (required) + optional title/author, submits dataService.addNovel;
 *   step 2 — TOC preview from the response with "View novel" / "Create job now".
 */
export function AddNovelDialog({
  open,
  onOpenChange,
  onAdded,
  onOpenNovel,
  onCreateJobNow,
}: AddNovelDialogProps) {
  const { toast } = useToast();
  const [sourceUrl, setSourceUrl] = useState('');
  const [title, setTitle] = useState('');
  const [author, setAuthor] = useState('');
  const [urlError, setUrlError] = useState<string | null>(null);
  const [serverError, setServerError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<AddNovelResponse | null>(null);
  /** Live registration progress polled from GET /api/scrape/progress. */
  const [progress, setProgress] = useState<ScrapeProgressResponse | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const startedAtRef = useRef<number | null>(null);

  // Poll the sidecar's progress registry while the registration POST is in
  // flight — real feedback ("TOC page 12/37") instead of a dead spinner.
  useEffect(() => {
    if (!submitting) return;
    startedAtRef.current = Date.now();
    setElapsed(0);
    let cancelled = false;
    const poll = async () => {
      try {
        const row = await dataService.scrapeProgress(sourceUrl.trim());
        if (!cancelled) setProgress(row);
      } catch {
        // Progress is best-effort — the POST itself decides success/failure.
        if (!cancelled) setProgress(null);
      }
    };
    void poll();
    const pollTimer = window.setInterval(() => void poll(), 1200);
    const tickTimer = window.setInterval(() => {
      if (startedAtRef.current !== null) {
        setElapsed(Math.floor((Date.now() - startedAtRef.current) / 1000));
      }
    }, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(pollTimer);
      window.clearInterval(tickTimer);
    };
  }, [submitting, sourceUrl]);

  useEffect(() => {
    if (!submitting) setProgress(null);
  }, [submitting]);

  function handleClose() {
    onOpenChange(false);
  }

  /** Reset so reopening starts at the form step. */
  function reset() {
    setSourceUrl('');
    setTitle('');
    setAuthor('');
    setUrlError(null);
    setServerError(null);
    setResult(null);
  }

  function handleOpenChange(next: boolean) {
    if (!next) reset();
    onOpenChange(next);
  }

  async function handleSubmit() {
    const urlValidationError = validateNovelUrl(sourceUrl);
    setUrlError(urlValidationError);
    if (urlValidationError !== null) return;

    setSubmitting(true);
    setServerError(null);
    try {
      const trimmedTitle = title.trim();
      const trimmedAuthor = author.trim();
      const response = await dataService.addNovel({
        source_url: sourceUrl.trim(),
        title: trimmedTitle === '' ? null : trimmedTitle,
        author: trimmedAuthor === '' ? null : trimmedAuthor,
      });
      setResult(response);
      onAdded();
    } catch (err: unknown) {
      const message = apiErrorMessage(err);
      setServerError(message);
      if (err instanceof ApiError && err.status === 409) {
        toast({
          variant: 'error',
          title: 'This novel is already registered',
          description: message,
        });
      } else {
        toast({
          variant: 'error',
          title: 'Could not add the novel',
          description: message,
        });
      }
    } finally {
      setSubmitting(false);
    }
  }

  const previewToc = result?.toc.slice(0, TOC_PREVIEW_LIMIT) ?? [];
  const remainingToc = result ? result.toc.length - previewToc.length : 0;

  return (
    <Dialog
      open={open}
      onOpenChange={handleOpenChange}
      title="Add novel"
      description={
        result
          ? 'Novel registered. Review the scraped table of contents, then open the novel or queue a job.'
          : 'Register a novel by URL. NovelSummary fetches its table of contents on add.'
      }
      footer={
        result ? (
          <>
            <Button variant="ghost" onClick={handleClose}>
              Close
            </Button>
            <Button
              variant="secondary"
              onClick={() => onCreateJobNow(result.novel, result.toc)}
            >
              Create job now
            </Button>
            <Button
              variant="primary"
              onClick={() => {
                onOpenNovel(result.novel);
                handleClose();
              }}
            >
              View novel
            </Button>
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={handleClose}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={submitting}
              onClick={() => void handleSubmit()}
            >
              {submitting ? 'Adding…' : 'Add novel'}
            </Button>
          </>
        )
      }
    >
      {result === null ? (
        <div className="dialog-form">
          <Input
            label="Novel URL"
            type="url"
            placeholder="https://example.com/novel/rebirth"
            value={sourceUrl}
            error={urlError}
            onChange={(e) => {
              setSourceUrl(e.target.value);
              if (urlError !== null) setUrlError(null);
            }}
          />
          <div className="field-row">
            <Input
              label="Title (optional)"
              value={title}
              placeholder="Defaults to the scraped title"
              onChange={(e) => setTitle(e.target.value)}
            />
            <Input
              label="Author (optional)"
              value={author}
              placeholder="Defaults to the scraped author"
              onChange={(e) => setAuthor(e.target.value)}
            />
          </div>
          {submitting && (
            <div className="add-progress" role="status" aria-live="polite">
              <div className="add-progress__phase">
                <span className="add-progress__dot" aria-hidden />
                {progress && progress.phase !== 'unknown'
                  ? progress.message || 'Working…'
                  : 'Contacting the site…'}
              </div>
              <div className="add-progress__detail">
                <span>
                  {progress?.page != null
                    ? `Page/chapter ${progress.page}${progress.total != null ? ` of ${progress.total}` : ''}`
                    : 'Large novels can take a minute or two'}
                </span>
                <span className="add-progress__elapsed">{elapsed}s</span>
              </div>
            </div>
          )}
          {serverError !== null && (
            <span className="field__error" role="alert">
              {serverError}
            </span>
          )}
        </div>
      ) : (
        <div className="dialog-form">
          <div className="dialog-form__summary">
            <strong>{result.novel.title}</strong>
            <span className="muted">{result.novel.source_url}</span>
          </div>
          {result.toc.length === 0 ? (
            <p className="dialog-form__hint">
              No TOC entries were returned. The novel is registered; chapters can be fetched by a
              job later.
            </p>
          ) : (
            <>
              <div className="toc-preview">
                {previewToc.map((entry) => (
                  <div key={entry.chapter_index} className="toc-preview__row">
                    <span className="toc-preview__index">{entry.chapter_index}</span>
                    <span className="toc-preview__title">
                      {entry.title ?? `Chapter ${entry.chapter_index}`}
                    </span>
                    <span className="toc-preview__badges">
                      <Badge status={entry.scrape_status} />
                      <Badge status={entry.summary_status} />
                    </span>
                  </div>
                ))}
              </div>
              {remainingToc > 0 && (
                <p className="toc-preview__more">…and {remainingToc} more</p>
              )}
            </>
          )}
        </div>
      )}
    </Dialog>
  );
}
