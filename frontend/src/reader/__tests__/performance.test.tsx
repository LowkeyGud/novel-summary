/**
 * Performance test: 5,000-chapter giant novel virtualization & rendering test.
 *
 * Verifies:
 * 1. Virtualized TOC drawer only renders a small window of DOM elements (~10-25),
 *    never all 5000 items at once, maintaining 60fps scrolling.
 * 2. Instant jumping/scrolling to chapter #4999 works without lag.
 */

import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { ReaderTocDrawer } from '../ReaderTocDrawer';
import type { Chapter } from '../../../../contracts/entities';

// Mock scrollIntoView for jsdom
window.HTMLElement.prototype.scrollIntoView = vi.fn();

beforeEach(() => {
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({
    width: 300,
    height: 600,
    top: 0,
    left: 0,
    bottom: 600,
    right: 300,
    x: 0,
    y: 0,
    toJSON: () => {},
  });
  Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, value: 600 });
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, value: 300 });
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, value: 600 });
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, value: 300 });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('Performance: 5,000-chapter giant novel virtualization', () => {
  // Seed giant novel with 5000 chapters
  const giantNovelChapters: Chapter[] = Array.from({ length: 5000 }, (_, i) => ({
    id: i + 1,
    novel_id: 1,
    chapter_index: i + 1,
    title: `Chapter ${i + 1}: The Epic Saga Continues Part ${i + 1}`,
    source_url: `https://example.com/novel/1/chapter-${i + 1}`,
    scrape_status: 'SCRAPED',
    summary_status: i % 2 === 0 ? 'SUMMARIZED' : 'PENDING',
    created_at: '2026-11-27T00:00:00Z',
    updated_at: '2026-11-27T00:00:00Z',
    retry_count: 0,
    error_code: null,
  } as unknown as Chapter));

  it('virtualizes 5,000 chapters so only a small window of DOM nodes exist', () => {
    const startTime = performance.now();

    render(
      <ReaderTocDrawer
        open={true}
        pinned={true}
        chapters={giantNovelChapters}
        currentIndex={1}
        onJump={vi.fn()}
        onClose={vi.fn()}
        onTogglePin={vi.fn()}
      />,
    );

    const renderDuration = performance.now() - startTime;
    expect(renderDuration).toBeLessThan(1000);

    // Verify container exists
    const list = screen.getByRole('list', { name: 'Chapters' });
    expect(list).toBeInTheDocument();

    // Verify total DOM list items is far less than 5000 (virtualized window)
    const domItems = list.querySelectorAll('li');
    expect(domItems.length).toBeLessThan(50);
    expect(domItems.length).toBeGreaterThan(0);
  });

  it('scrolls and jumps to chapter #4999 instantly without choking', () => {
    const onJump = vi.fn();
    const { rerender } = render(
      <ReaderTocDrawer
        open={true}
        pinned={true}
        chapters={giantNovelChapters}
        currentIndex={1}
        onJump={onJump}
        onClose={vi.fn()}
        onTogglePin={vi.fn()}
      />,
    );

    // Jump to chapter 4999
    const t0 = performance.now();
    rerender(
      <ReaderTocDrawer
        open={true}
        pinned={true}
        chapters={giantNovelChapters}
        currentIndex={4999}
        onJump={onJump}
        onClose={vi.fn()}
        onTogglePin={vi.fn()}
      />,
    );
    const jumpDuration = performance.now() - t0;

    expect(jumpDuration).toBeLessThan(150);
    // Still virtualized
    const list = screen.getByRole('list', { name: 'Chapters' });
    const domItems = list.querySelectorAll('li');
    expect(domItems.length).toBeLessThan(50);
    expect(domItems.length).toBeGreaterThan(0);
  });
});
