import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import type { Chapter } from '../../../contracts/entities';
import { FailedChapterPanel } from './FailedChapterPanel';

function makeChapter(chapter_index: number, overrides: Partial<Chapter> = {}): Chapter {
  return {
    id: chapter_index,
    novel_id: 1,
    chapter_index,
    title: null,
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

afterEach(cleanup);

describe('FailedChapterPanel', () => {
  it('renders nothing when there are no failed chapters', () => {
    const { container } = render(
      <FailedChapterPanel chapters={[makeChapter(1, { summary_status: 'SUMMARIZED' })]} />,
    );
    expect(container.firstChild).toBeNull();
    expect(screen.queryByText('Failed chapters')).not.toBeInTheDocument();
  });

  it('groups failed chapters by code with the human message and a count', () => {
    const chapters = [
      makeChapter(3, {
        scrape_status: 'FAILED',
        error_message: "selectors_stale: no configured 'input' selector matched",
        title: 'The Awakening',
      }),
      makeChapter(4, {
        scrape_status: 'FAILED',
        error_message: "selectors_stale: no configured 'input' selector matched",
      }),
      makeChapter(7, {
        summary_status: 'FAILED',
        error_message: 'timeout: response not detected within 180000 ms',
      }),
    ];
    render(<FailedChapterPanel chapters={chapters} />);

    expect(screen.getByRole('region', { name: 'Failed chapters' })).toBeInTheDocument();
    expect(screen.getByText('selectors_stale')).toBeInTheDocument();
    expect(
      screen.getByText(
        'The AI site layout changed. Run the selector doctor and update the selectors in Settings.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByText('timeout')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '#3, #4' }));
    expect(screen.getByText('#3')).toBeInTheDocument();
    expect(screen.getByText('The Awakening')).toBeInTheDocument();
    expect(screen.getByText('Chapter 4')).toBeInTheDocument();
    // Per-group chapter counts.
    expect(screen.getByText('2')).toBeInTheDocument();
    expect(screen.getByText('1')).toBeInTheDocument();
  });

  it('renders the retry button and fires onRetry on click', () => {
    const onRetry = vi.fn();
    render(
      <FailedChapterPanel
        chapters={[makeChapter(2, { scrape_status: 'FAILED', error_message: 'timeout: slow' })]}
        onRetry={onRetry}
      />,
    );
    const button = screen.getByRole('button', { name: 'Retry failed chapters' });
    expect(button).toBeInTheDocument();
    fireEvent.click(button);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('disables the retry button and swaps the label while retrying', () => {
    render(
      <FailedChapterPanel
        chapters={[makeChapter(2, { scrape_status: 'FAILED', error_message: 'timeout: slow' })]}
        onRetry={() => {}}
        retrying
      />,
    );
    expect(screen.getByRole('button', { name: 'Retrying…' })).toBeDisabled();
  });

  it('shows the retry error via an alert role', () => {
    render(
      <FailedChapterPanel
        chapters={[makeChapter(2, { scrape_status: 'FAILED', error_message: 'timeout: slow' })]}
        retryError="cannot retry-failed job in status DONE"
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('cannot retry-failed job in status DONE');
  });
});
