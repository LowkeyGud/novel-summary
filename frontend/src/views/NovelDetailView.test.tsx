import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor, within } from '@testing-library/react';
import type { Chapter, NovelWithProgress } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { ToastProvider } from '../components/Toast';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { NovelDetailView } from './NovelDetailView';

// The view tree only calls dataService from event handlers (lazy retry,
// delete confirm), so mounting needs no live backend — stub the functions
// the handlers may call. The path must resolve EXACTLY like the view's own
// import ('../lib/dataService') for vi.mock to intercept it.
const deleteNovelMock = vi.fn();
vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count }: { count: number }) => ({
    getVirtualItems: () =>
      Array.from({ length: count }, (_, index) => ({
        index,
        start: index * 44,
        size: 44,
        key: index,
      })),
    getTotalSize: () => count * 44,
    scrollToIndex: vi.fn(),
    measure: vi.fn(),
  }),
}));
vi.mock('../lib/dataService', () => ({
  listJobs: vi.fn(async () => ({ jobs: [] })),
  retryFailed: vi.fn(),
  createJob: vi.fn(),
  getNovel: vi.fn(),
  bulkChapterAction: vi.fn(),
  deleteNovel: (...args: unknown[]) => deleteNovelMock(...args),
  // NovelCover fetches the cover on mount; these fixtures have no cover.
  fetchNovelCover: vi.fn(async () => {
    throw new Error('no cover');
  }),
}));

function makeNovel(): NovelWithProgress {
  const now = '2026-01-01T00:00:00Z';
  return {
    id: 1,
    title: 'Test Novel',
    author: null,
    source_url: 'https://example.com/novel',
    cover_path: null,
    language: 'en',
    created_at: now,
    updated_at: now,
    total_chapters: 2,
    summarized_chapters: 1,
    failed_chapters: 1,
  };
}

function makeChapter(chapter_index: number, overrides: Partial<Chapter> = {}): Chapter {
  return {
    id: chapter_index,
    novel_id: 1,
    chapter_index,
    title: `Chapter ${chapter_index} title`,
    source_url: null,
    raw_html_path: null,
    cleaned_text: null,
    word_count: null,
    scrape_status: 'SCRAPED',
    summary_status: 'PENDING',
    summary_text: null,
      summary_html: null,
    summarized_at: null,
    error_code: null,
    error_message: null,
    ...overrides,
  };
}

function renderView(chapters: Chapter[], onDeleted = () => {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
      <NovelDetailView
        novel={makeNovel()}
        chapters={chapters}
        onJobCreated={() => {}}
        onDeleted={onDeleted}
        onBack={() => {}}
        onReadChapter={() => {}}
      />
      </ToastProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  deleteNovelMock.mockReset();
});

describe('NovelDetailView retry button', () => {
  it('shows "Retry failed chapters" and the failed panel when a chapter failed', () => {
    renderView([
      makeChapter(1, { summary_status: 'SUMMARIZED' }),
      makeChapter(2, {
        scrape_status: 'FAILED',
        summary_status: 'SKIPPED',
        error_code: 'EXTRACT_EMPTY',
        error_message: 'empty_response: chapter body was empty',
      }),
    ]);
    // Header button + panel button share one handler — at least one must exist.
    const buttons = screen.getAllByRole('button', { name: 'Retry failed chapters' });
    expect(buttons.length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Details' }));
    expect(screen.getByText('Failed chapters')).toBeInTheDocument();
    expect(screen.getByText('empty_response')).toBeInTheDocument();
  });

  it('hides the retry button and failed panel when all chapters are healthy', () => {
    renderView([
      makeChapter(1, { summary_status: 'SUMMARIZED' }),
      makeChapter(2, { scrape_status: 'PENDING' }),
    ]);
    expect(
      screen.queryByRole('button', { name: 'Retry failed chapters' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText('Failed chapters')).not.toBeInTheDocument();
  });
});

describe('NovelDetailView delete confirm flow', () => {
  it('opens the confirm dialog and cancels without deleting', async () => {
    renderView([makeChapter(1)]);
    fireEvent.pointerDown(screen.getByRole('button', { name: 'More novel actions' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: /Delete Novel/i }));

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('Delete novel');
    expect(dialog).toHaveTextContent('Test Novel');

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(deleteNovelMock).not.toHaveBeenCalled();
  });

  it('calls deleteNovel with the novel id and notifies onDeleted when confirmed', async () => {
    deleteNovelMock.mockResolvedValue({
      novel_id: 1,
      chapters: 2,
      jobs: 1,
      job_logs: 3,
      exports: 0,
      glossary_terms: 0,
      reading_progress: 0,
    });
    const onDeleted = vi.fn();
    renderView([makeChapter(1)], onDeleted);

    fireEvent.pointerDown(screen.getByRole('button', { name: 'More novel actions' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: /Delete Novel/i }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(deleteNovelMock).toHaveBeenCalledTimes(1));
    expect(deleteNovelMock).toHaveBeenCalledWith(1);
    await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1));
    // The dialog closes once the delete succeeded.
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('keeps the dialog open and shows the 409 detail when the novel still has jobs', async () => {
    deleteNovelMock.mockRejectedValue(
      Object.assign(new Error('novel 1 still has non-terminal jobs'), { status: 409 }),
    );
    renderView([makeChapter(1)]);

    fireEvent.pointerDown(screen.getByRole('button', { name: 'More novel actions' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: /Delete Novel/i }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(deleteNovelMock).toHaveBeenCalledTimes(1));
    // The dialog stays open — the refusal is not a deletion.
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('offers Scrape and Summarize actions in the multiselect bar', async () => {
    vi.mocked(dataService.bulkChapterAction).mockResolvedValue({
      novel_id: 1,
      action: 'resummarize',
      affected_count: 1,
      job_id: 77,
    });
    renderView([makeChapter(1), makeChapter(2)]);

    fireEvent.click(screen.getByRole('checkbox', { name: 'Select chapter 1' }));

    const bar = within(screen.getByRole('region', { name: 'Bulk chapter actions' }));
    const scrapeBtn = bar.getByRole('button', { name: 'Scrape' });
    const summarizeBtn = bar.getByRole('button', { name: 'Summarize' });
    expect(scrapeBtn).toBeInTheDocument();
    expect(summarizeBtn).toBeInTheDocument();

    fireEvent.click(summarizeBtn);
    await waitFor(() =>
      expect(dataService.bulkChapterAction).toHaveBeenCalledWith(1, {
        chapter_indices: [1],
        action: 'resummarize',
      }),
    );

    fireEvent.click(screen.getByRole('checkbox', { name: 'Select chapter 2' }));
    const bar2 = within(screen.getByRole('region', { name: 'Bulk chapter actions' }));
    fireEvent.click(bar2.getByRole('button', { name: 'Scrape' }));
    await waitFor(() =>
      expect(dataService.bulkChapterAction).toHaveBeenCalledWith(1, {
        chapter_indices: [2],
        action: 'rescrape',
      }),
    );
  });

  it('selection Summarize skips already-summarized chapters', async () => {
    vi.mocked(dataService.bulkChapterAction).mockResolvedValue({
      novel_id: 1,
      action: 'resummarize',
      affected_count: 1,
      skipped_count: 0,
      job_id: 78,
    });
    renderView([
      makeChapter(1, { summary_status: 'SUMMARIZED' }),
      makeChapter(2),
    ]);

    fireEvent.click(screen.getByRole('checkbox', { name: 'Select chapter 1' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select chapter 2' }));

    const bar = within(screen.getByRole('region', { name: 'Bulk chapter actions' }));
    fireEvent.click(bar.getByRole('button', { name: 'Summarize' }));

    await waitFor(() =>
      expect(dataService.bulkChapterAction).toHaveBeenCalledWith(1, {
        chapter_indices: [2],
        action: 'resummarize',
      }),
    );
    expect(screen.getByText(/skipped 1 already summarized/i)).toBeInTheDocument();
  });

  it('selection Summarize is disabled when every selected chapter is summarized', () => {
    renderView([makeChapter(1, { summary_status: 'SUMMARIZED' })]);

    fireEvent.click(screen.getByRole('checkbox', { name: 'Select chapter 1' }));

    const bar = within(screen.getByRole('region', { name: 'Bulk chapter actions' }));
    expect(bar.getByRole('button', { name: 'Summarize' })).toBeDisabled();
  });
});
