import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import type { Chapter, NovelWithProgress } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { ToastProvider } from './Toast';
import { CreateJobDialog } from './CreateJobDialog';

vi.mock('../lib/dataService', () => ({
  getSummarizerHealth: vi.fn(),
  getSettings: vi.fn(),
  createJob: vi.fn(),
  updateSetting: vi.fn(),
  listProviderPresets: vi.fn(),
}));

vi.mock('../lib/qualityApi', () => ({
  listCustomPresets: vi.fn(),
}));

function makeNovel(overrides: Partial<NovelWithProgress> = {}): NovelWithProgress {
  return {
    id: 42,
    title: 'Test Novel',
    author: 'Author',
    source_url: 'https://example.com/novel',
    total_chapters: 1500,
    summarized_count: 10,
    scraped_count: 1500,
    status: 'ONGOING',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  } as NovelWithProgress;
}

function makeChapters(count: number, summarizedUpTo = 0): Chapter[] {
  return Array.from({ length: count }, (_, i) => {
    const idx = i + 1;
    return {
      id: idx,
      novel_id: 42,
      chapter_index: idx,
      title: `Chapter ${idx}`,
      source_url: `https://example.com/ch/${idx}`,
      scrape_status: 'SCRAPED',
      summary_status: idx <= summarizedUpTo ? 'SUMMARIZED' : 'PENDING',
      word_count: 2000,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    } as unknown as Chapter;
  });
}

function renderDialog(props: Partial<React.ComponentProps<typeof CreateJobDialog>> = {}) {
  const defaultProps: React.ComponentProps<typeof CreateJobDialog> = {
    novel: makeNovel(),
    chapters: makeChapters(1500, 10),
    open: true,
    onClose: vi.fn(),
    onCreated: vi.fn(),
    onOpenSettings: vi.fn(),
    ...props,
  };
  return {
    ...render(
      <ToastProvider>
        <CreateJobDialog {...defaultProps} />
      </ToastProvider>,
    ),
    props: defaultProps,
  };
}

describe('CreateJobDialog', () => {
  afterEach(() => {
    cleanup();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    Element.prototype.scrollIntoView = vi.fn();
    vi.mocked(dataService.getSummarizerHealth).mockResolvedValue({
      providers: [
        { provider_id: 'chatgpt', last_doctor_status: 'degraded' },
        { provider_id: 'gemini', last_doctor_status: 'ok' },
      ],
      active_provider_id: 'chatgpt',
    } as never);
    vi.mocked(dataService.getSettings).mockResolvedValue({
      settings: [{ key: 'summarizer.parallel_lanes', value: '20' }],
    } as never);
    vi.mocked(dataService.createJob).mockResolvedValue({ id: 99 } as never);
    vi.mocked(dataService.listProviderPresets).mockResolvedValue({
      presets: [
        { id: 'chatgpt', name: 'ChatGPT', url: 'https://chatgpt.com/', builtin: true, applied: true, verified: true },
        { id: 'gemini', name: 'Gemini', url: 'https://gemini.google.com/app', builtin: true, applied: false, verified: true },
      ],
      applied_id: 'chatgpt',
    } as never);
  });

  it('defaults outputMode to ORIGINAL when chapters are empty', () => {
    renderDialog({ chapters: [], novel: makeNovel({ total_chapters: 0 }) });
    const originalBtn = screen.getByRole('radio', { name: 'Original' });
    expect(originalBtn).toHaveAttribute('aria-checked', 'true');
  });

  it('handles 1,500+ chapters with numeric inputs and quick-range pills', () => {
    renderDialog({ chapters: makeChapters(1500, 10) });

    const startInput = screen.getByLabelText('Start chapter') as HTMLInputElement;
    const endInput = screen.getByLabelText('End chapter') as HTMLInputElement;
    expect(startInput.value).toBe('11');
    expect(endInput.value).toBe('1500');

    fireEvent.click(screen.getByRole('button', { name: 'Next 10' }));
    expect(startInput.value).toBe('11');
    expect(endInput.value).toBe('20');

    fireEvent.click(screen.getByRole('button', { name: 'Next 25' }));
    expect(endInput.value).toBe('35');

    fireEvent.click(screen.getByRole('button', { name: 'All remaining' }));
    expect(endInput.value).toBe('1500');

    fireEvent.change(startInput, { target: { value: '1495' } });
    fireEvent.click(screen.getByRole('button', { name: 'Next 10' }));
    expect(endInput.value).toBe('1500');
  });

  it('shows inline validation errors and disables submit buttons', () => {
    renderDialog({ chapters: makeChapters(100, 0) });

    const startInput = screen.getByLabelText('Start chapter') as HTMLInputElement;
    const endInput = screen.getByLabelText('End chapter') as HTMLInputElement;

    fireEvent.change(startInput, { target: { value: '50' } });
    fireEvent.change(endInput, { target: { value: '10' } });

    expect(
      screen.getByText('End chapter must be greater than or equal to start chapter.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create and start' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add to queue' })).toBeDisabled();
  });

  it('does not render any Advanced options', () => {
    renderDialog({ chapters: makeChapters(100, 0) });

    expect(
      screen.queryByRole('button', { name: /Advanced options/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText('AI Provider')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Parallel lanes')).not.toBeInTheDocument();
    expect(screen.queryByText(/Save these as my defaults/i)).not.toBeInTheDocument();
  });

  it('submits chapters, output mode, default provider and global lanes', async () => {
    renderDialog({ chapters: makeChapters(50, 0) });

    // Wait for the Settings-derived defaults (provider + lanes) to land.
    expect(await screen.findByRole('checkbox', { name: 'ChatGPT' })).toBeInTheDocument();
    await waitFor(() => {
      expect(
        (screen.getByLabelText('Concurrent tabs (total)') as HTMLInputElement).value,
      ).toBe('20');
    });

    fireEvent.click(screen.getByRole('button', { name: 'Create and start' }));

    await waitFor(() => {
      expect(dataService.createJob).toHaveBeenCalledTimes(1);
    });
    expect(dataService.createJob).toHaveBeenCalledWith({
      novel_id: 42,
      start_chapter_index: 1,
      end_chapter_index: 50,
      output_mode: 'SUMMARY',
      provider_ids: ['chatgpt'],
      lanes: 20,
    });
    expect(dataService.updateSetting).not.toHaveBeenCalled();
  });

  it('shows the globally configured lane count from Settings', async () => {
    renderDialog({ chapters: makeChapters(20, 0) });

    expect(await screen.findByText(/ChatGPT 20 tabs/)).toBeInTheDocument();
  });

  it('splits total tabs across selected providers and submits both', async () => {
    renderDialog({ chapters: makeChapters(50, 0) });

    expect(await screen.findByRole('checkbox', { name: 'Gemini' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Gemini' }));

    const tabsInput = screen.getByLabelText('Concurrent tabs (total)');
    fireEvent.change(tabsInput, { target: { value: '10' } });

    expect(await screen.findByText(/ChatGPT 5 tabs, Gemini 5 tabs/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Create and start' }));
    await waitFor(() => {
      expect(dataService.createJob).toHaveBeenCalledTimes(1);
    });
    expect(dataService.createJob).toHaveBeenCalledWith(
      expect.objectContaining({ provider_ids: ['chatgpt', 'gemini'], lanes: 10 }),
    );
  });

  it('blocks submit when no provider is selected', async () => {
    renderDialog({ chapters: makeChapters(50, 0) });

    expect(await screen.findByRole('checkbox', { name: 'ChatGPT' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('checkbox', { name: 'ChatGPT' }));

    expect(await screen.findByText('Select at least one provider.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create and start' })).toBeDisabled();
  });

  it('guards Fix in Settings with discard confirmation when dirty', async () => {
    const { props } = renderDialog({ chapters: makeChapters(50, 0) });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Fix in Settings' })).toBeInTheDocument();
    });

    const startInput = screen.getByLabelText('Start chapter') as HTMLInputElement;
    fireEvent.change(startInput, { target: { value: '5' } });

    fireEvent.click(screen.getByRole('button', { name: 'Fix in Settings' }));
    expect(screen.getByText('Discard your changes to this job?')).toBeInTheDocument();
    expect(props.onOpenSettings).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(props.onClose).toHaveBeenCalledTimes(1);
    expect(props.onOpenSettings).toHaveBeenCalledWith('providers');
  });
});
