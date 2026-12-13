import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { NovelHealthPanel } from '../NovelHealthPanel';
import { NovelStatsPanel } from '../NovelStatsPanel';
import { CatchMeUpModal } from '../CatchMeUpModal';
import { LibraryUpdatesPanel } from '../LibraryUpdatesPanel';

describe('Novel detail overhaul panels', () => {
  it('renders NovelHealthPanel with issues and triggers re-scrape', () => {
    const onRescrape = vi.fn();
    render(
      <NovelHealthPanel
        isLoading={false}
        onRescrapeChapters={onRescrape}
        report={{
          novel_id: 1,
          missing_numbers: [3],
          duplicate_titles: [
            { chapter_id: 10, chapter_index: 4, title: 'Dup', reason: 'Duplicate of chapter 2' },
          ],
          short_chapters: [
            { chapter_id: 11, chapter_index: 5, title: 'Short', reason: 'Only 12 words' },
          ],
          quality_flagged: [],
        }}
      />,
    );
    expect(screen.getByText('3 issues')).toBeTruthy();
    fireEvent.click(screen.getByText('Re-scrape 1 flagged'));
    expect(onRescrape).toHaveBeenCalledWith([11]);
  });

  it('renders NovelStatsPanel with WPM and session count', () => {
    render(
      <NovelStatsPanel
        isLoading={false}
        sessions={[
          {
            id: 's1',
            novel_id: 1,
            chapter_id: 1,
            started_at: '2026-12-01T10:00:00Z',
            duration_seconds: 60,
            words_read: 250,
          },
        ]}
      />,
    );
    expect(screen.getByText('250')).toBeTruthy();
    expect(screen.getByText('Words / min')).toBeTruthy();
  });

  it('renders CatchMeUpModal with stored summaries', () => {
    render(
      <CatchMeUpModal
        open={true}
        onClose={() => {}}
        chapters={[
          {
            id: 1,
            novel_id: 1,
            chapter_index: 1,
            title: 'Arrival',
            source_url: null,
            raw_html_path: null,
            cleaned_text: null,
            word_count: 1000,
            scrape_status: 'SCRAPED',
            summary_status: 'SUMMARIZED',
            summary_text: 'Hero arrives at the sect.',
            summary_html: null,
            summarized_at: null,
            error_code: null,
            error_message: null,
            is_starred: true,
          },
        ]}
      />,
    );
    expect(screen.getByText('Hero arrives at the sect.')).toBeTruthy();
    expect(screen.getByText('Starred')).toBeTruthy();
  });

  it('renders LibraryUpdatesPanel with unread delta', () => {
    const onOpen = vi.fn();
    render(
      <LibraryUpdatesPanel
        isLoading={false}
        onOpenNovel={onOpen}
        updates={[
          {
            novel_id: 7,
            title: 'Chronicle',
            total_chapters: 100,
            unread_chapters: 12,
            unsummarized_chapters: 4,
            updated_at: '2026-12-01T10:00:00Z',
          },
        ]}
      />,
    );
    expect(screen.getByText('Chronicle')).toBeTruthy();
    fireEvent.click(screen.getByText('Open'));
    expect(onOpen).toHaveBeenCalledWith(7);
  });
});
