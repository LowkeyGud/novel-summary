import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
import { ReaderView } from '../ReaderView';
import { ToastProvider } from '../../components/Toast';
import * as dataService from '../../lib/dataService';
import type { Chapter, NovelWithProgress } from '../../../../contracts/entities';

// Spy on dataService methods in beforeEach instead of module-level mock

const mockNovel: NovelWithProgress = {
  id: 1,
  title: 'Test Novel',
  author: 'Author',
  source_url: 'https://example.com/novel/1',
  cover_url: null,
  status: 'reading',
  total_chapters: 2,
  scraped_chapters: 2,
  summarized_chapters: 2,
  created_at: '2026-11-27T00:00:00Z',
  updated_at: '2026-11-27T00:00:00Z',
} as unknown as NovelWithProgress;

const mockChapters: Chapter[] = [
  {
    id: 1,
    novel_id: 1,
    chapter_index: 1,
    title: 'Chapter 1',
    source_url: 'https://example.com/novel/1/1',
    scrape_status: 'SCRAPED',
    summary_status: 'SUMMARIZED',
    created_at: '2026-11-27T00:00:00Z',
    updated_at: '2026-11-27T00:00:00Z',
    retry_count: 0,
    error_code: null,
  } as unknown as Chapter,
];

describe('Bug 1: ActivePane model in Split mode', () => {
  beforeEach(() => {
    window.localStorage.clear();
    if (!window.matchMedia) {
      Object.defineProperty(window, 'matchMedia', {
        writable: true,
        value: vi.fn().mockImplementation((query: string) => ({
          matches: false,
          media: query,
          onchange: null,
          addListener: vi.fn(),
          removeListener: vi.fn(),
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
          dispatchEvent: vi.fn(),
        })),
      });
    }
    HTMLElement.prototype.scrollBy = vi.fn();
    HTMLElement.prototype.scrollTo = vi.fn();
    vi.spyOn(dataService, 'getSummary').mockResolvedValue({
      chapter_index: 1,
      title: 'Chapter 1',
      summary_text: 'Summary paragraph one.\n\nSummary paragraph two.',
      word_count: 6,
    } as never);
    vi.spyOn(dataService, 'getChapterContent').mockResolvedValue({
      chapter_index: 1,
      title: 'Chapter 1',
      text: 'Original paragraph one.\n\nOriginal paragraph two.',
      word_count: 6,
    } as never);
    vi.spyOn(dataService, 'getReadingProgress').mockResolvedValue({ positions: [] } as never);
    vi.spyOn(dataService, 'putReadingProgress').mockResolvedValue({} as never);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('scrolls the Original pane when Original is clicked in Split mode', async () => {
    render(
      <ToastProvider>
        <ReaderView
          novel={mockNovel}
          chapters={mockChapters}
          chapterIndex={1}
          mode="dock"
          onToggleMode={vi.fn()}
          onNavigateChapter={vi.fn()}
          onClose={vi.fn()}
        />
      </ToastProvider>,
    );

    // Switch to Split mode
    const splitBtn = await screen.findByRole('button', { name: /split/i });
    fireEvent.click(splitBtn);

    await waitFor(() => {
      expect(screen.getByText(/Original paragraph one/i)).toBeInTheDocument();
    });

    const panes = document.querySelectorAll('.reader-pane__scroller');
    expect(panes.length).toBe(2);
    const summaryPane = panes[0] as HTMLElement;
    const originalPane = panes[1] as HTMLElement;

    const summaryScrollBy = vi.fn();
    const originalScrollBy = vi.fn();
    const summaryScrollTo = vi.fn();
    const originalScrollTo = vi.fn();
    summaryPane.scrollBy = summaryScrollBy;
    originalPane.scrollBy = originalScrollBy;
    summaryPane.scrollTo = summaryScrollTo;
    originalPane.scrollTo = originalScrollTo;

    // Click Original pane to make it active
    fireEvent.pointerDown(originalPane);
    fireEvent.click(originalPane);

    // Press ArrowDown, PageDown, End, Home
    fireEvent.keyDown(window, { key: 'ArrowDown' });
    fireEvent.keyDown(window, { key: 'PageDown' });
    fireEvent.keyDown(window, { key: 'End' });
    fireEvent.keyDown(window, { key: 'Home' });

    expect(originalScrollBy).toHaveBeenCalledTimes(2);
    expect(originalScrollTo).toHaveBeenCalledTimes(2);
    expect(summaryScrollBy).not.toHaveBeenCalled();
    expect(summaryScrollTo).not.toHaveBeenCalled();

    // Tab switches active pane back to Summary
    fireEvent.keyDown(window, { key: 'Tab' });
    fireEvent.keyDown(window, { key: 'j' });
    expect(summaryScrollBy).toHaveBeenCalledTimes(1);

    // Keys must not scroll when focus is in an input
    const input = document.createElement('input');
    document.body.appendChild(input);
    input.focus();
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(summaryScrollBy).toHaveBeenCalledTimes(1);
    document.body.removeChild(input);
  });
});
