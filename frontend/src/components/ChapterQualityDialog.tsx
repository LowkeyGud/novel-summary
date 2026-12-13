/**
 * Chapter quality tools (Phase 4, task 5).
 *
 * Regenerate a chapter (always with the prompt preset configured in
 * Settings → Providers — the single control surface), compare the live
 * summary with any stored version side by side, restore an older version,
 * and rate the active summary with 👍/👎 (which feeds the local per-preset
 * stats in Settings).
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import type { Chapter, SummaryVersion } from '../../../contracts/entities';
import { Button } from './Button';
import { Dialog } from './Dialog';
import { useToast } from './Toast';
import { formatTimestamp } from '../lib/format';
import * as qualityApi from '../lib/qualityApi';
import { summarizeCompare } from '../lib/promptTemplate';
import '../styles/summary-quality.css';

interface Props {
  chapter: Chapter | null;
  open: boolean;
  onClose: () => void;
  /** Reload the chapter list after a restore or a new summary. */
  onChanged?: () => void;
}

export function ChapterQualityDialog({ chapter, open, onClose, onChanged }: Props) {
  const { toast } = useToast();
  const [versions, setVersions] = useState<SummaryVersion[]>([]);
  const [compareVersion, setCompareVersion] = useState<number | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [jobId, setJobId] = useState<number | null>(null);

  const chapterId = chapter?.id ?? null;

  const loadVersions = useCallback(async () => {
    if (chapterId === null) return;
    try {
      const res = await qualityApi.listVersions(chapterId);
      setVersions(res.versions);
      setError(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [chapterId]);

  useEffect(() => {
    if (!open || chapterId === null) return;
    setCompareVersion(null);
    setJobId(null);
    setError(null);
    void loadVersions();
  }, [open, chapterId, loadVersions]);

  const active = versions[0] ?? null;
  const selected = useMemo(
    () => (compareVersion === null ? null : versions.find((row) => row.version === compareVersion) ?? null),
    [compareVersion, versions],
  );
  const comparison = selected ? summarizeCompare(chapter?.summary_text ?? null, selected.summary_text) : null;

  async function regenerate() {
    if (chapterId === null) return;
    setBusy('regenerate');
    try {
      const res = await qualityApi.regenerateChapter(chapterId, {});
      setJobId(res.job?.id ?? null);
      toast({
        variant: 'success',
        title: res.detail || 'Regeneration queued',
        description: 'The new summary becomes the active version when the job finishes.',
      });
      onChanged?.();
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not start the regeneration',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(null);
    }
  }

  async function restore(version: number) {
    if (chapterId === null) return;
    setBusy(`restore-${version}`);
    try {
      const res = await qualityApi.regenerateChapter(chapterId, { restore_version: version });
      toast({ variant: 'success', title: res.detail || `Restored version ${version}` });
      onChanged?.();
      await loadVersions();
      setCompareVersion(null);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not restore the version',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(null);
    }
  }

  async function rate(rating: number) {
    if (chapterId === null) return;
    setBusy('rate');
    try {
      const next = active?.rating === rating ? 0 : rating;
      await qualityApi.sendFeedback(chapterId, next);
      await loadVersions();
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not save the rating',
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(null);
    }
  }

  if (chapter === null) return null;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={`Summary quality — chapter ${chapter.chapter_index}`}
      description={chapter.title ?? undefined}
      footer={
        <Button variant="ghost" onClick={onClose}>
          Close
        </Button>
      }
      className="quality-dialog"
    >
      {error !== null && <p className="prompt-presets__error">{error}</p>}

      <div className="quality-dialog__actions">
        <Button
          variant="primary"
          onClick={() => void regenerate()}
          disabled={busy !== null || chapter.scrape_status !== 'SCRAPED'}
          title={
            chapter.scrape_status === 'SCRAPED'
              ? 'Queue a single-chapter job with the preset from Settings → Providers'
              : 'The chapter text is not available'
          }
        >
          Regenerate
        </Button>
        <div className="quality-dialog__thumbs" role="group" aria-label="Rate the active summary">
          <button
            type="button"
            className={`quality-thumb${active?.rating === 1 ? ' quality-thumb--on' : ''}`}
            aria-pressed={active?.rating === 1}
            disabled={busy !== null || active === null}
            onClick={() => void rate(1)}
            title="This summary is good"
          >
            👍
          </button>
          <button
            type="button"
            className={`quality-thumb${active?.rating === -1 ? ' quality-thumb--on' : ''}`}
            aria-pressed={active?.rating === -1}
            disabled={busy !== null || active === null}
            onClick={() => void rate(-1)}
            title="This summary is bad"
          >
            👎
          </button>
        </div>
        <Button variant="ghost" onClick={() => void loadVersions()} disabled={busy !== null}>
          Refresh versions
        </Button>
      </div>

      {jobId !== null && (
        <p className="field__hint" role="status">
          Job #{jobId} queued. It runs in the background; press “Refresh versions” when it
          finishes to compare the new summary.
        </p>
      )}

      <div className="quality-dialog__body">
        <section className="quality-dialog__history" aria-label="Version history">
          <h3 className="prompt-presets__subtitle">
            Version history ({versions.length})
          </h3>
          {versions.length === 0 ? (
            <p className="field__hint">No versions stored yet — regenerate once to start.</p>
          ) : (
            <ul className="quality-history">
              {versions.map((version) => (
                <li
                  key={version.id}
                  className={`quality-history__row${compareVersion === version.version ? ' quality-history__row--active' : ''}`}
                >
                  <div>
                    <strong>v{version.version}</strong> · {version.preset} ·{' '}
                    {version.source === 'merge' ? 'split/merge' : version.source}
                    {version.rating === 1 ? ' · 👍' : version.rating === -1 ? ' · 👎' : ''}
                  </div>
                  <div className="field__hint">
                    {formatTimestamp(version.created_at)} · {version.summary_text.length} chars
                  </div>
                  <div className="quality-history__actions">
                    <Button
                      size="sm"
                      variant={compareVersion === version.version ? 'primary' : 'ghost'}
                      onClick={() =>
                        setCompareVersion((current) =>
                          current === version.version ? null : version.version,
                        )
                      }
                    >
                      {compareVersion === version.version ? 'Hide' : 'Compare'}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busy !== null || version.version === active?.version}
                      onClick={() => void restore(version.version)}
                      title={
                        version.version === active?.version
                          ? 'This version is already active'
                          : 'Make this version the active summary'
                      }
                    >
                      Restore
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        {comparison !== null && (
          <section className="quality-compare" aria-label="Side-by-side comparison">
            <div className="quality-compare__pane">
              <h4>Current (active)</h4>
              <pre>{comparison.current || 'No summary yet.'}</pre>
            </div>
            <div className="quality-compare__pane">
              <h4>v{selected?.version} — {selected?.preset}</h4>
              <pre>{comparison.version}</pre>
            </div>
            {comparison.identical && (
              <p className="field__hint">These two versions are identical.</p>
            )}
          </section>
        )}
      </div>
    </Dialog>
  );
}
