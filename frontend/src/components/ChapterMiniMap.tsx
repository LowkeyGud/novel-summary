import { useMemo } from 'react';
import type { Chapter } from '../../../contracts/entities';
import { Tooltip } from './ui';

interface ChapterMiniMapProps {
  chapters: readonly Chapter[];
  readChapters?: ReadonlySet<number>;
  currentChapterIndex?: number | null;
  onJumpToChapter: (chapterIndex: number) => void;
}

const MAX_BUCKETS = 240;

type BucketState = 'failed' | 'read' | 'summarized' | 'scraped' | 'pending';

const STATE_HEIGHT_PCT: Record<BucketState, number> = {
  failed: 100,
  read: 100,
  summarized: 82,
  scraped: 62,
  pending: 38,
};

function classifyChapter(ch: Chapter, readChapters?: ReadonlySet<number>): BucketState {
  if (ch.scrape_status === 'FAILED' || ch.summary_status === 'FAILED') return 'failed';
  if (ch.is_read || readChapters?.has(ch.chapter_index)) return 'read';
  if (ch.summary_status === 'SUMMARIZED') return 'summarized';
  if (ch.scrape_status === 'SCRAPED') return 'scraped';
  return 'pending';
}

/**
 * Reading-progress mini-map aggregating up to ~240 buckets.
 * Uses both semantic colour tokens and bar height so state is not colour-only.
 */
export function ChapterMiniMap({
  chapters,
  readChapters,
  currentChapterIndex,
  onJumpToChapter,
}: ChapterMiniMapProps) {
  const buckets = useMemo(() => {
    if (chapters.length === 0) return [];
    const bucketSize = Math.max(1, Math.ceil(chapters.length / MAX_BUCKETS));
    const out: Array<{
      startIndex: number;
      endIndex: number;
      jumpIndex: number;
      dominant: BucketState;
      hasCurrent: boolean;
      summaryText: string;
    }> = [];

    for (let i = 0; i < chapters.length; i += bucketSize) {
      const slice = chapters.slice(i, i + bucketSize);
      const counts: Record<BucketState, number> = {
        failed: 0,
        read: 0,
        summarized: 0,
        scraped: 0,
        pending: 0,
      };
      let hasCurrent = false;
      for (const ch of slice) {
        counts[classifyChapter(ch, readChapters)] += 1;
        if (currentChapterIndex != null && ch.chapter_index === currentChapterIndex) {
          hasCurrent = true;
        }
      }

      // Dominant state (failed surfaces if any failed in bucket)
      let dominant: BucketState = 'pending';
      if (counts.failed > 0) {
        dominant = 'failed';
      } else {
        const order: BucketState[] = ['read', 'summarized', 'scraped', 'pending'];
        let best = -1;
        for (const st of order) {
          if (counts[st] > best) {
            best = counts[st];
            dominant = st;
          }
        }
      }

      const startIdx = slice[0].chapter_index;
      const endIdx = slice[slice.length - 1].chapter_index;
      const parts: string[] = [];
      if (counts.read > 0) parts.push(`${counts.read} read`);
      if (counts.summarized > 0) parts.push(`${counts.summarized} summarized`);
      if (counts.scraped > 0) parts.push(`${counts.scraped} scraped`);
      if (counts.failed > 0) parts.push(`${counts.failed} failed`);
      if (counts.pending > 0) parts.push(`${counts.pending} pending`);

      const rangeLabel =
        startIdx === endIdx ? `Chapter ${startIdx}` : `Chapters ${startIdx}–${endIdx}`;

      out.push({
        startIndex: startIdx,
        endIndex: endIdx,
        jumpIndex: slice[0].chapter_index,
        dominant,
        hasCurrent,
        summaryText: `${rangeLabel}: ${parts.join(', ')}`,
      });
    }
    return out;
  }, [chapters, readChapters, currentChapterIndex]);

  if (buckets.length === 0) return null;

  return (
    <div className="detail__minimap-wrap" role="region" aria-label="Reading progress mini-map">
      <div className="detail__minimap">
        {buckets.map((b) => (
          <Tooltip key={b.startIndex} content={b.summaryText}>
            <button
              type="button"
              className={`detail__minimap-seg is-${b.dominant}${b.hasCurrent ? ' is-current' : ''}`}
              style={{ height: `${STATE_HEIGHT_PCT[b.dominant]}%` }}
              aria-label={b.summaryText}
              onClick={() => onJumpToChapter(b.jumpIndex)}
            />
          </Tooltip>
        ))}
      </div>
      <div className="detail__minimap-legend" aria-hidden="true">
        <span className="detail__minimap-legend-item">
          <i className="is-read" /> Read
        </span>
        <span className="detail__minimap-legend-item">
          <i className="is-summarized" /> Summarized
        </span>
        <span className="detail__minimap-legend-item">
          <i className="is-scraped" /> Scraped
        </span>
        <span className="detail__minimap-legend-item">
          <i className="is-pending" /> Pending
        </span>
        <span className="detail__minimap-legend-item">
          <i className="is-failed" /> Failed
        </span>
      </div>
    </div>
  );
}
