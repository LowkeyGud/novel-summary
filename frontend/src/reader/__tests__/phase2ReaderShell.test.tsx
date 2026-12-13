/**
 * Phase 2 of the reader refactor — pinned TOC push, no reading-pane key
 * hijack, a `? Keys` jump into the Keyboard tab, and safe annotation
 * actions (two-step delete, clipboard failure feedback).
 */

import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
import { ReaderView } from '../ReaderView';
import { AnnotationsDrawer } from '../AnnotationsDrawer';
import { ToastProvider } from '../../components/Toast';
import * as dataService from '../../lib/dataService';
import type {
  Chapter,
  NovelWithProgress,
  ReaderAnnotation,
} from '../../../../contracts/entities';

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
  },
  {
    id: 2,
    novel_id: 1,
    chapter_index: 2,
    title: 'Chapter 2',
    source_url: 'https://example.com/novel/1/2',
    scrape_status: 'SCRAPED',
    summary_status: 'SUMMARIZED',
    created_at: '2026-11-27T00:00:00Z',
    updated_at: '2026-11-27T00:00:00Z',
    retry_count: 0,
    error_code: null,
  },
] as unknown as Chapter[];

const bookmark: ReaderAnnotation = {
  id: 5,
  novel_id: 1,
  chapter_index: 1,
  kind: 'bookmark',
  mode: 'summary',
  color: null,
  start_offset: null,
  end_offset: null,
  excerpt: null,
  note: null,
  position: 0.42,
  created_at: '2026-12-05T10:00:00Z',
  updated_at: '2026-12-05T10:00:00Z',
};

function renderReader() {
  return render(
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
}

/** Report a wide dock so a pinned TOC pushes instead of overlaying. */
class WideResizeObserver {
  constructor(private readonly callback: ResizeObserverCallback) {}
  observe() {
    this.callback(
      [{ contentRect: { width: 900 } } as unknown as ResizeObserverEntry],
      this as unknown as ResizeObserver,
    );
  }
  unobserve() {}
  disconnect() {}
}

describe('Phase 2: pinned table of contents', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.localStorage.setItem('reader.tocPinned', '1');
    vi.stubGlobal('ResizeObserver', WideResizeObserver);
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
      summary_text: 'Summary paragraph one.',
      word_count: 3,
    } as never);
    vi.spyOn(dataService, 'getChapterContent').mockResolvedValue({
      chapter_index: 1,
      title: 'Chapter 1',
      text: 'Original paragraph one.',
      word_count: 3,
    } as never);
    vi.spyOn(dataService, 'getReadingProgress').mockResolvedValue({ positions: [] } as never);
    vi.spyOn(dataService, 'putReadingProgress').mockResolvedValue({} as never);
    vi.spyOn(dataService, 'listReaderAnnotations').mockResolvedValue({
      annotations: [],
    } as never);
    vi.spyOn(dataService, 'getTtsVoices').mockResolvedValue({
      engine: 'system',
      voices: [],
    } as never);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('pushes the panes beside a pinned TOC in a wide dock', async () => {
    const { container } = renderReader();
    await waitFor(() => {
      expect(container.querySelector('.reader-shell__panes--toc-pushed')).not.toBeNull();
    });
  });

  it('does not hijack arrow keys while the TOC is pinned open', async () => {
    const { container } = renderReader();
    await waitFor(() => {
      expect(container.querySelector('.reader-toc__list')).not.toBeNull();
    });
    const list = container.querySelector<HTMLElement>('.reader-toc__list');
    const listScroll = vi.fn();
    if (list !== null) list.scrollBy = listScroll;
    fireEvent.keyDown(window, { key: 'ArrowDown' });
    fireEvent.keyDown(window, { key: 'ArrowUp' });
    expect(listScroll).not.toHaveBeenCalled();
  });
});

describe('Phase 2: status bar keys button', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.stubGlobal('ResizeObserver', WideResizeObserver);
    HTMLElement.prototype.scrollBy = vi.fn();
    HTMLElement.prototype.scrollTo = vi.fn();
    vi.spyOn(dataService, 'getSummary').mockResolvedValue({
      chapter_index: 1,
      title: 'Chapter 1',
      summary_text: 'Summary paragraph one.',
      word_count: 3,
    } as never);
    vi.spyOn(dataService, 'getChapterContent').mockResolvedValue({
      chapter_index: 1,
      title: 'Chapter 1',
      text: 'Original paragraph one.',
      word_count: 3,
    } as never);
    vi.spyOn(dataService, 'getReadingProgress').mockResolvedValue({ positions: [] } as never);
    vi.spyOn(dataService, 'putReadingProgress').mockResolvedValue({} as never);
    vi.spyOn(dataService, 'listReaderAnnotations').mockResolvedValue({
      annotations: [],
    } as never);
    vi.spyOn(dataService, 'getTtsVoices').mockResolvedValue({
      engine: 'system',
      voices: [],
    } as never);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('opens the settings panel directly on the Keyboard tab', async () => {
    renderReader();
    fireEvent.click(await screen.findByRole('button', { name: 'Keys' }));
    const tab = await screen.findByRole('tab', { name: 'Keyboard' });
    expect(tab.getAttribute('aria-selected')).toBe('true');
  });
});

describe('Phase 2: annotations drawer safety', () => {
  beforeEach(() => {
    vi.spyOn(dataService, 'updateReaderAnnotation').mockResolvedValue({} as never);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  const renderDrawer = (annotations: ReaderAnnotation[]) =>
    render(
      <ToastProvider>
        <AnnotationsDrawer
          open
          novelId={1}
          novel={{ id: 1, title: 'Test Novel' }}
          chapters={mockChapters}
          annotations={annotations}
          onNavigate={vi.fn()}
          onChanged={vi.fn()}
          onClose={vi.fn()}
        />
      </ToastProvider>,
    );

  it('requires a confirmation before deleting an annotation', async () => {
    const remove = vi
      .spyOn(dataService, 'deleteReaderAnnotation')
      .mockResolvedValue(undefined as never);
    renderDrawer([bookmark]);

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(remove).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /Confirm/ }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith(bookmark.id));
  });

  it('reports a clipboard failure instead of claiming success', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockRejectedValue(new Error('denied')) },
    });
    renderDrawer([bookmark]);

    fireEvent.click(screen.getByRole('button', { name: 'Copy MD' }));
    await waitFor(() => expect(screen.getByText('Copy failed')).toBeInTheDocument());
  });
});

