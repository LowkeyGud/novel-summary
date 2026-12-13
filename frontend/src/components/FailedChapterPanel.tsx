import { useState } from 'react';
import { ChevronDown, ChevronRight, RotateCcw } from 'lucide-react';
import type { Chapter } from '../../../contracts/entities';
import { groupFailures, humanMessage } from '../lib/errorCodes';
import { Button, Chip } from './ui';

export interface FailedChapterPanelProps {
  /** All chapters of the novel; failed ones are filtered + grouped here. */
  chapters: Chapter[];
  /** Novel ID for persisting collapse state. */
  novelId?: number;
  /** When given, shows the "Retry failed chapters" button (view owns the logic). */
  onRetry?: () => void;
  /** Optional per-group retry handler. */
  onRetryGroup?: (code: string | null, chapters: Chapter[]) => void;
  retrying?: boolean;
  retryError?: string | null;
}

function formatRangeSummary(chapters: Chapter[]): { preview: string; extra: number } {
  const sorted = [...chapters].sort((a, b) => a.chapter_index - b.chapter_index);
  if (sorted.length <= 2) {
    return {
      preview: sorted.map((c) => `#${c.chapter_index}`).join(', '),
      extra: 0,
    };
  }
  return {
    preview: `#${sorted[0].chapter_index}, #${sorted[1].chapter_index}`,
    extra: sorted.length - 2,
  };
}

/**
 * Presentational panel summarizing failed chapters grouped by stable error
 * code, with actionable guidance per group. Collapsible (collapsed by default
 * when >3 failures) and persists state in localStorage.
 */
export function FailedChapterPanel({
  chapters,
  novelId,
  onRetry,
  onRetryGroup,
  retrying = false,
  retryError = null,
}: FailedChapterPanelProps) {
  const groups = groupFailures(chapters);
  const totalFailed = groups.reduce((sum, g) => sum + g.chapters.length, 0);
  const storageKey = novelId != null ? `ns.failedPanel.collapsed.${novelId}` : 'ns.failedPanel.collapsed';

  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved !== null) return saved === '1';
    } catch {
      // ignore storage errors
    }
    return totalFailed > 3;
  });

  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});

  if (groups.length === 0) return null;

  const toggleCollapsed = () => {
    const next = !collapsed;
    setCollapsed(next);
    try {
      localStorage.setItem(storageKey, next ? '1' : '0');
    } catch {
      // ignore
    }
  };

  const toggleGroup = (key: string) => {
    setExpandedGroups((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <section className="failed-panel card" aria-label="Failed chapters">
      <div className="failed-panel__head">
        <button
          type="button"
          className="failed-panel__toggle"
          onClick={toggleCollapsed}
          aria-expanded={!collapsed}
        >
          {collapsed ? <ChevronRight size={16} /> : <ChevronDown size={16} />}
          <h2 className="failed-panel__title">Failed chapters</h2>
          <Chip variant="danger">{totalFailed}</Chip>
        </button>
        {onRetry && (
          <Button variant="secondary" size="sm" onClick={onRetry} disabled={retrying}>
            <RotateCcw size={14} />
            {retrying ? 'Retrying…' : 'Retry failed chapters'}
          </Button>
        )}
      </div>

      {retryError && (
        <p className="failed-panel__error" role="alert">
          {retryError}
        </p>
      )}

      {!collapsed && (
        <div className="failed-panel__groups">
          {groups.map((group) => {
            const groupKey = group.code ?? 'unknown';
            const isExpanded = Boolean(expandedGroups[groupKey]);
            const summary = formatRangeSummary(group.chapters);
            return (
              <div key={groupKey} className="failed-panel__group">
                <div className="failed-panel__group-head">
                  <div className="failed-panel__group-info">
                    <h3 className="failed-panel__code">
                      {group.code ?? 'Unknown error'}
                      <span className="failed-panel__count">{group.chapters.length}</span>
                    </h3>
                    {group.code && (
                      <p className="failed-panel__hint">{humanMessage(group.code)}</p>
                    )}
                  </div>
                  <div className="failed-panel__group-actions">
                    <button
                      type="button"
                      className="failed-panel__range-chip"
                      onClick={() => toggleGroup(groupKey)}
                      aria-expanded={isExpanded}
                      title={isExpanded ? 'Collapse chapter list' : 'Expand chapter list'}
                    >
                      {summary.preview}
                      {summary.extra > 0 ? ` +${summary.extra}` : ''}
                    </button>
                    {(onRetryGroup || onRetry) && (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={retrying}
                        onClick={() =>
                          onRetryGroup
                            ? onRetryGroup(group.code, group.chapters)
                            : onRetry?.()
                        }
                      >
                        Retry all in group
                      </Button>
                    )}
                  </div>
                </div>
                {isExpanded && (
                  <ul className="failed-panel__chapters">
                    {group.chapters.map((chapter) => (
                      <li key={chapter.id} className="failed-panel__chapter">
                        <span className="failed-panel__chapter-index">
                          #{chapter.chapter_index}
                        </span>
                        <span className="failed-panel__chapter-title">
                          {chapter.title ?? `Chapter ${chapter.chapter_index}`}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
