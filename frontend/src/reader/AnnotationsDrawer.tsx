/**
 * AnnotationsDrawer — saved-content collection (bookmarks, highlights, notes),
 * with tag filtering, markdown notes, markdown export, and quick navigation.
 *
 * The drawer is an in-reader surface: in dock mode it is anchored inside the
 * reader shell (absolute, not a window-wide fixed panel). Its header is two
 * rows — title + compact actions, then kind/tag filters — so it never
 * overflows at 340px dock width.
 */

import { useMemo, useState } from 'react';
import type { Chapter, NovelWithProgress, ReaderAnnotation } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { useToast } from '../components/Toast';
import { cx } from '../lib/cx';
import { HIGHLIGHT_COLORS } from './readerSettings';
import {
  downloadMarkdownFile,
  exportAnnotationsToMarkdown,
  renderNoteMarkdown,
} from './markdownUtils';
import {
  Bookmark,
  Check,
  Highlighter,
  StickyNote,
  X,
} from 'lucide-react';

export interface AnnotationsDrawerProps {
  open: boolean;
  novelId: number;
  novel?: NovelWithProgress | { id: number; title: string; author?: string | null };
  chapters: Chapter[];
  annotations: ReaderAnnotation[];
  /** Jumps to the annotation's chapter + position (pane mode included). */
  onNavigate: (annotation: ReaderAnnotation) => void;
  onChanged: () => void;
  onClose: () => void;
}

type KindFilter = 'all' | 'bookmark' | 'highlight' | 'note';

const KIND_ORDER: Record<string, number> = { bookmark: 0, highlight: 1, note: 2 };

/** `Jan 5, 14:32` — enough to tell two bookmarks in one chapter apart. */
function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** Human-readable anchor for a bookmark card (position %, pane, chapter). */
function describeBookmark(annotation: ReaderAnnotation): string {
  const percent = Math.round(Math.max(0, Math.min(1, annotation.position)) * 100);
  return `${percent}% through the ${annotation.mode} pane`;
}

export function AnnotationsDrawer({
  open,
  novelId,
  novel,
  chapters,
  annotations,
  onNavigate,
  onChanged,
  onClose,
}: AnnotationsDrawerProps) {
  const { toast } = useToast();
  const [filter, setFilter] = useState<KindFilter>('all');
  const [selectedTag, setSelectedTag] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draft, setDraft] = useState('');
  /** Two-step delete: the id awaiting inline confirmation. */
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);

  // Extract all #tags found in notes
  const allTags = useMemo(() => {
    const set = new Set<string>();
    for (const ann of annotations) {
      if (ann.note) {
        const matches = ann.note.match(/#([a-zA-Z0-9_-]+)/g);
        if (matches) {
          for (const m of matches) set.add(m);
        }
      }
    }
    return [...set].sort();
  }, [annotations]);

  const chapterTitle = useMemo(() => {
    const map = new Map<number, string>();
    for (const chapter of chapters) {
      map.set(chapter.chapter_index, chapter.title ?? `Chapter ${chapter.chapter_index}`);
    }
    return map;
  }, [chapters]);

  const hasActiveFilters = filter !== 'all' || selectedTag !== null;

  const groups = useMemo(() => {
    const visible = annotations.filter((a) => {
      if (filter !== 'all' && a.kind !== filter) return false;
      if (selectedTag !== null) {
        if (!a.note || !a.note.includes(selectedTag)) return false;
      }
      return true;
    });

    const byChapter = new Map<number, ReaderAnnotation[]>();
    for (const annotation of visible) {
      const list = byChapter.get(annotation.chapter_index) ?? [];
      list.push(annotation);
      byChapter.set(annotation.chapter_index, list);
    }

    return [...byChapter.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([chapterIndex, items]) => ({
        chapterIndex,
        items: [...items].sort((a, b) => {
          const kindOrder = (KIND_ORDER[a.kind] ?? 9) - (KIND_ORDER[b.kind] ?? 9);
          if (kindOrder !== 0) return kindOrder;
          return (a.start_offset ?? -1) - (b.start_offset ?? -1);
        }),
      }));
  }, [annotations, filter, selectedTag]);

  if (!open) return null;

  async function saveNote(annotation: ReaderAnnotation, note: string) {
    try {
      await dataService.updateReaderAnnotation(annotation.id, { note });
      setEditingId(null);
      onChanged();
    } catch (err) {
      toast({ variant: 'error', title: 'Save failed', description: apiErrorMessage(err) });
    }
  }

  async function recolor(annotation: ReaderAnnotation, color: (typeof HIGHLIGHT_COLORS)[number]['value']) {
    try {
      await dataService.updateReaderAnnotation(annotation.id, { color });
      onChanged();
    } catch (err) {
      toast({ variant: 'error', title: 'Update failed', description: apiErrorMessage(err) });
    }
  }

  async function remove(annotation: ReaderAnnotation) {
    try {
      await dataService.deleteReaderAnnotation(annotation.id);
      setConfirmDeleteId(null);
      onChanged();
      toast({ variant: 'info', title: 'Deleted', description: 'The saved item was removed.' });
    } catch (err) {
      toast({ variant: 'error', title: 'Delete failed', description: apiErrorMessage(err) });
    }
  }

  function handleExportMarkdown() {
    const novelObj = novel ?? { id: novelId, title: `Novel #${novelId}` };
    const md = exportAnnotationsToMarkdown(novelObj, chapters, annotations);
    const safeTitle = novelObj.title.replace(/[^a-zA-Z0-9_-]/g, '_');
    downloadMarkdownFile(`${safeTitle}-highlights.md`, md);
    toast({
      variant: 'info',
      title: 'Highlights Exported',
      description: 'Downloaded markdown file with all highlights and notes.',
    });
  }

  function handleCopyMarkdown() {
    const novelObj = novel ?? { id: novelId, title: `Novel #${novelId}` };
    const md = exportAnnotationsToMarkdown(novelObj, chapters, annotations);
    void navigator.clipboard
      .writeText(md)
      .then(() => {
        toast({
          variant: 'info',
          title: 'Copied to Clipboard',
          description: 'All highlights and notes copied in Markdown format.',
        });
      })
      .catch(() => {
        toast({
          variant: 'error',
          title: 'Copy failed',
          description: 'Clipboard access was denied — use Export .md instead.',
        });
      });
  }

  function clearFilters() {
    setFilter('all');
    setSelectedTag(null);
  }

  return (
    <aside
      className="reader-drawer"
      data-reader-overlay="annotations"
      role="dialog"
      aria-modal="true"
      aria-label="Annotations collection"
    >
      <header className="reader-drawer__head">
        <div className="reader-drawer__title-row">
          <h2 className="reader-drawer__title">Annotations ({annotations.length})</h2>
          <div className="reader-drawer__header-actions">
            <button
              type="button"
              className="btn btn--xs btn--subtle"
              onClick={handleCopyMarkdown}
              title="Copy all highlights and notes to clipboard"
            >
              Copy MD
            </button>
            <button
              type="button"
              className="btn btn--xs btn--secondary"
              onClick={handleExportMarkdown}
              title="Download all highlights and notes as a Markdown file"
            >
              Export .md
            </button>
            <button
              type="button"
              className="reader-drawer__close"
              onClick={onClose}
              aria-label="Close collection"
            >
              <X size={16} aria-hidden="true" />
            </button>
          </div>
        </div>

        <div className="reader-drawer__filters-row">
          {/* Kind Filters */}
          <div className="reader-drawer__filters" role="group" aria-label="Kind filter">
            {(['all', 'bookmark', 'highlight', 'note'] as KindFilter[]).map((kind) => (
              <button
                key={kind}
                type="button"
                aria-pressed={filter === kind}
                className={cx('reader-drawer__filter', filter === kind && 'reader-drawer__filter--active')}
                onClick={() => setFilter(kind)}
              >
                {kind === 'all' ? 'All' : `${kind}s`}
              </button>
            ))}
          </div>

          {/* Tag Filters */}
          {allTags.length > 0 && (
            <div className="reader-drawer__tags-filter" role="group" aria-label="Tag filter">
              <button
                type="button"
                aria-pressed={selectedTag === null}
                className={cx('reader-tag-chip', selectedTag === null && 'reader-tag-chip--active')}
                onClick={() => setSelectedTag(null)}
              >
                All tags
              </button>
              {allTags.map((t) => (
                <button
                  key={t}
                  type="button"
                  aria-pressed={selectedTag === t}
                  className={cx('reader-tag-chip', selectedTag === t && 'reader-tag-chip--active')}
                  onClick={() => setSelectedTag(selectedTag === t ? null : t)}
                >
                  {t}
                </button>
              ))}
            </div>
          )}
        </div>
      </header>

      <div className="reader-drawer__body">
        {groups.length === 0 && (
          <div className="reader-drawer__empty">
            <p className="muted">
              {annotations.length === 0
                ? 'Nothing saved yet. Select text to highlight it, or bookmark a position.'
                : 'No annotations match the active filters.'}
            </p>
            {annotations.length > 0 && hasActiveFilters && (
              <button type="button" className="btn btn--xs btn--secondary" onClick={clearFilters}>
                Clear filters
              </button>
            )}
          </div>
        )}
        {groups.map((group) => (
          <section key={group.chapterIndex} className="reader-drawer__chapter">
            <h3>
              #{group.chapterIndex} — {chapterTitle.get(group.chapterIndex) ?? `Chapter ${group.chapterIndex}`}
            </h3>
            {group.items.map((annotation) => {
              const colorSwatch =
                annotation.color !== null
                  ? HIGHLIGHT_COLORS.find((c) => c.value === annotation.color)?.swatch ?? null
                  : null;
              return (
                <article
                  key={annotation.id}
                  className={cx('reader-annotation', `reader-annotation--${annotation.kind}`)}
                >
                  <button
                    type="button"
                    className="reader-annotation__goto"
                    onClick={() => onNavigate(annotation)}
                    title="Jump to this passage in reader"
                  >
                    <span className="reader-annotation__kind">
                      {annotation.kind === 'bookmark' && <Bookmark size={13} aria-hidden="true" />}
                      {annotation.kind === 'highlight' && <Highlighter size={13} aria-hidden="true" />}
                      {annotation.kind === 'note' && <StickyNote size={13} aria-hidden="true" />}
                      {colorSwatch !== null && (
                        <span
                          className="reader-annotation__swatch"
                          style={{ background: colorSwatch }}
                          aria-hidden="true"
                        />
                      )}
                    </span>
                    <span className="reader-annotation__text">
                      {annotation.kind === 'bookmark' ? (
                        <>
                          <span className="reader-annotation__bookmark-title">
                            {chapterTitle.get(annotation.chapter_index) ??
                              `Chapter ${annotation.chapter_index}`}
                          </span>
                          <span className="reader-annotation__bookmark-meta">
                            {describeBookmark(annotation)} · {formatTimestamp(annotation.created_at)}
                          </span>
                        </>
                      ) : annotation.excerpt !== null && annotation.excerpt.trim().length > 0 ? (
                        annotation.excerpt
                      ) : annotation.note !== null && annotation.note.trim().length > 0 ? (
                        annotation.note
                      ) : (
                        `Position ${Math.round(annotation.position * 100)}%`
                      )}
                    </span>
                    <span className="reader-annotation__mode">{annotation.mode}</span>
                  </button>

                  {annotation.kind === 'note' && (
                    <div className="reader-annotation__note">
                      {editingId === annotation.id ? (
                        <>
                          <textarea
                            value={draft}
                            rows={3}
                            onChange={(e) => setDraft(e.target.value)}
                            placeholder="Markdown note (#tag, **bold**, *italic*)..."
                            aria-label="Note text"
                          />
                          <div className="reader-annotation__quick-tags">
                            {['#character', '#quote', '#plot', '#clue'].map((quickTag) => (
                              <button
                                key={quickTag}
                                type="button"
                                className="reader-tag-chip reader-tag-chip--quick"
                                onClick={() => setDraft((prev) => `${prev} ${quickTag}`.trim())}
                              >
                                +{quickTag}
                              </button>
                            ))}
                          </div>
                          <div className="reader-annotation__actions">
                            <button
                              type="button"
                              className="btn btn--sm btn--secondary"
                              onClick={() => void saveNote(annotation, draft)}
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              className="btn btn--sm btn--ghost"
                              onClick={() => setEditingId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </>
                      ) : (
                        annotation.note !== null && (
                          <div
                            className="reader-annotation__note-content"
                            dangerouslySetInnerHTML={{ __html: renderNoteMarkdown(annotation.note) }}
                          />
                        )
                      )}
                    </div>
                  )}

                  <div className="reader-annotation__actions">
                    {annotation.kind === 'highlight' && (
                      <div className="reader-annotation__recolor">
                        {HIGHLIGHT_COLORS.map((color) => (
                          <button
                            key={color.value}
                            type="button"
                            className="reader-selection-menu__color"
                            style={{ background: color.swatch }}
                            aria-label={`Change to ${color.label}`}
                            title={`Change to ${color.label}`}
                            onClick={() => void recolor(annotation, color.value)}
                          />
                        ))}
                      </div>
                    )}
                    {annotation.kind === 'note' && (
                      <button
                        type="button"
                        className="reader-annotation__action"
                        onClick={() => {
                          setEditingId(annotation.id);
                          setDraft(annotation.note ?? '');
                        }}
                      >
                        Edit
                      </button>
                    )}
                    {confirmDeleteId === annotation.id ? (
                      <>
                        <button
                          type="button"
                          className="reader-annotation__action reader-annotation__action--danger"
                          onClick={() => void remove(annotation)}
                        >
                          <Check size={12} aria-hidden="true" /> Confirm?
                        </button>
                        <button
                          type="button"
                          className="reader-annotation__action"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="reader-annotation__action reader-annotation__action--danger"
                        onClick={() => setConfirmDeleteId(annotation.id)}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                </article>
              );
            })}
          </section>
        ))}
      </div>
      <footer className="reader-drawer__foot muted">
        {annotations.length} saved {annotations.length === 1 ? 'item' : 'items'} · novel #{novelId}
      </footer>
    </aside>
  );
}
