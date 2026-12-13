import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, fireEvent, cleanup } from '@testing-library/react';
import { SHORTCUT_GROUPS, useAppShortcuts, useReaderShortcuts } from './shortcuts';

// ---------------------------------------------------------------------------
// Harnesses
// ---------------------------------------------------------------------------

function AppHarness(props: {
  onOpenSearch: () => void;
  onQuit: () => void;
  onOpenCommandPalette?: () => void;
  onOpenShortcuts?: () => void;
}) {
  useAppShortcuts({
    onOpenSearch: props.onOpenSearch,
    onQuit: props.onQuit,
    onOpenCommandPalette: props.onOpenCommandPalette,
    onOpenShortcuts: props.onOpenShortcuts,
  });
  return <div>app</div>;
}

function ReaderHarness(props: {
  onClose: () => void;
  onPrevChapter: () => void;
  onNextChapter: () => void;
}) {
  useReaderShortcuts({
    onClose: props.onClose,
    onPrevChapter: props.onPrevChapter,
    onNextChapter: props.onNextChapter,
  });
  return <div>reader</div>;
}

/** Mount a bare Radix-style dialog node (isModalOpen matches [role="dialog"]). */
function mountFakeDialog(): () => void {
  const node = document.createElement('div');
  node.setAttribute('role', 'dialog');
  document.body.appendChild(node);
  return () => node.remove();
}

/**
 * Dispatch a keydown like a real browser would: on the focused element (the
 * event target our guards read), bubbling up to the window listener. Falls
 * back to window when nothing holds focus.
 */
function keyDown(init: { key: string; ctrlKey?: boolean; altKey?: boolean }) {
  const target = document.activeElement ?? window;
  fireEvent(
    target === document.body ? window : target,
    new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }),
  );
}

afterEach(() => {
  cleanup();
  document.body.textContent = '';
});

// ---------------------------------------------------------------------------
// App shortcuts (Ctrl+K / Ctrl+Q)
// ---------------------------------------------------------------------------

describe('useAppShortcuts', () => {
  it('Ctrl+K calls onOpenSearch', () => {
    const onOpenSearch = vi.fn();
    const onQuit = vi.fn();
    render(<AppHarness onOpenSearch={onOpenSearch} onQuit={onQuit} />);
    keyDown({ key: 'k', ctrlKey: true });
    expect(onOpenSearch).toHaveBeenCalledTimes(1);
    expect(onQuit).not.toHaveBeenCalled();
  });

  it('Ctrl+Shift+P calls onOpenCommandPalette', () => {
    const onOpenSearch = vi.fn();
    const onQuit = vi.fn();
    const onOpenCommandPalette = vi.fn();
    render(
      <AppHarness
        onOpenSearch={onOpenSearch}
        onQuit={onQuit}
        onOpenCommandPalette={onOpenCommandPalette}
      />
    );
    fireEvent(
      window,
      new KeyboardEvent('keydown', { key: 'p', ctrlKey: true, shiftKey: true, bubbles: true })
    );
    expect(onOpenCommandPalette).toHaveBeenCalledTimes(1);
  });

  it('? calls onOpenShortcuts when not in text input', () => {
    const onOpenSearch = vi.fn();
    const onQuit = vi.fn();
    const onOpenShortcuts = vi.fn();
    render(
      <AppHarness
        onOpenSearch={onOpenSearch}
        onQuit={onQuit}
        onOpenShortcuts={onOpenShortcuts}
      />
    );
    fireEvent(window, new KeyboardEvent('keydown', { key: '?', bubbles: true }));
    expect(onOpenShortcuts).toHaveBeenCalledTimes(1);
  });

  it('Ctrl+Q calls onQuit', () => {
    const onOpenSearch = vi.fn();
    const onQuit = vi.fn();
    render(<AppHarness onOpenSearch={onOpenSearch} onQuit={onQuit} />);
    keyDown({ key: 'q', ctrlKey: true });
    expect(onQuit).toHaveBeenCalledTimes(1);
    expect(onOpenSearch).not.toHaveBeenCalled();
  });

  it('plain keys and other modifiers do nothing', () => {
    const onOpenSearch = vi.fn();
    const onQuit = vi.fn();
    render(<AppHarness onOpenSearch={onOpenSearch} onQuit={onQuit} />);
    keyDown({ key: 'k' });
    keyDown({ key: 'q' });
    keyDown({ key: 'k', altKey: true });
    expect(onOpenSearch).not.toHaveBeenCalled();
    expect(onQuit).not.toHaveBeenCalled();
  });

  it('Ctrl+K is suppressed while a dialog is open, Ctrl+Q still works', () => {
    const onOpenSearch = vi.fn();
    const onQuit = vi.fn();
    render(<AppHarness onOpenSearch={onOpenSearch} onQuit={onQuit} />);
    const removeDialog = mountFakeDialog();
    try {
      keyDown({ key: 'k', ctrlKey: true });
      expect(onOpenSearch).not.toHaveBeenCalled();
      keyDown({ key: 'q', ctrlKey: true });
      expect(onQuit).toHaveBeenCalledTimes(1);
    } finally {
      removeDialog();
    }
  });

  it('Ctrl+K works while focus is inside a text input', () => {
    const onOpenSearch = vi.fn();
    render(<AppHarness onOpenSearch={onOpenSearch} onQuit={() => {}} />);
    const input = document.createElement('input');
    document.body.appendChild(input);
    input.focus();
    keyDown({ key: 'k', ctrlKey: true });
    expect(onOpenSearch).toHaveBeenCalledTimes(1);
  });

  it('handler updates apply without re-rendering the listener', () => {
    // The hook stores the latest handlers in a ref; a new spy set must win.
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = render(<AppHarness onOpenSearch={first} onQuit={() => {}} />);
    rerender(<AppHarness onOpenSearch={second} onQuit={() => {}} />);
    keyDown({ key: 'k', ctrlKey: true });
    expect(second).toHaveBeenCalledTimes(1);
    expect(first).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// Reader shortcuts (←/→ / Esc)
// ---------------------------------------------------------------------------

describe('useReaderShortcuts', () => {
  function makeHandlers() {
    return { onClose: vi.fn(), onPrevChapter: vi.fn(), onNextChapter: vi.fn() };
  }

  it('ArrowRight/ArrowLeft call the chapter handlers', () => {
    const h = makeHandlers();
    render(<ReaderHarness onClose={h.onClose} onPrevChapter={h.onPrevChapter} onNextChapter={h.onNextChapter} />);
    keyDown({ key: 'ArrowRight' });
    keyDown({ key: 'ArrowLeft' });
    expect(h.onNextChapter).toHaveBeenCalledTimes(1);
    expect(h.onPrevChapter).toHaveBeenCalledTimes(1);
    expect(h.onClose).not.toHaveBeenCalled();
  });

  it('Escape calls onClose', () => {
    const h = makeHandlers();
    render(<ReaderHarness onClose={h.onClose} onPrevChapter={h.onPrevChapter} onNextChapter={h.onNextChapter} />);
    keyDown({ key: 'Escape' });
    expect(h.onClose).toHaveBeenCalledTimes(1);
    expect(h.onPrevChapter).not.toHaveBeenCalled();
    expect(h.onNextChapter).not.toHaveBeenCalled();
  });

  it('arrows are ignored while focus is in a text-entry target', () => {
    const h = makeHandlers();
    render(<ReaderHarness onClose={h.onClose} onPrevChapter={h.onPrevChapter} onNextChapter={h.onNextChapter} />);
    const input = document.createElement('input');
    document.body.appendChild(input);
    input.focus();
    keyDown({ key: 'ArrowRight' });
    keyDown({ key: 'Escape' });
    // Escape still closes the reader even from an input — the reader hosts
    // no text entry, and Esc-in-input has no native meaning to protect.
    expect(h.onClose).toHaveBeenCalledTimes(1);
    expect(h.onNextChapter).not.toHaveBeenCalled();
    expect(h.onPrevChapter).not.toHaveBeenCalled();
  });

  it('everything stands down while a dialog is open (dialog owns Esc)', () => {
    const h = makeHandlers();
    render(<ReaderHarness onClose={h.onClose} onPrevChapter={h.onPrevChapter} onNextChapter={h.onNextChapter} />);
    const removeDialog = mountFakeDialog();
    try {
      keyDown({ key: 'Escape' });
      keyDown({ key: 'ArrowRight' });
      keyDown({ key: 'ArrowLeft' });
      expect(h.onClose).not.toHaveBeenCalled();
      expect(h.onNextChapter).not.toHaveBeenCalled();
      expect(h.onPrevChapter).not.toHaveBeenCalled();
    } finally {
      removeDialog();
    }
  });

  it('modifier-combo arrows are left alone', () => {
    const h = makeHandlers();
    render(<ReaderHarness onClose={h.onClose} onPrevChapter={h.onPrevChapter} onNextChapter={h.onNextChapter} />);
    keyDown({ key: 'ArrowRight', ctrlKey: true });
    keyDown({ key: 'ArrowRight', altKey: true });
    expect(h.onNextChapter).not.toHaveBeenCalled();
  });

  it('stops responding after unmount', () => {
    const h = makeHandlers();
    const { unmount } = render(
      <ReaderHarness onClose={h.onClose} onPrevChapter={h.onPrevChapter} onNextChapter={h.onNextChapter} />,
    );
    unmount();
    keyDown({ key: 'Escape' });
    expect(h.onClose).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// Cheatsheet metadata (rendered in Settings)
// ---------------------------------------------------------------------------

describe('SHORTCUT_GROUPS', () => {
  it('documents every implemented shortcut', () => {
    const entries = SHORTCUT_GROUPS.flatMap((group) => group.shortcuts);
    const actions = entries.map((entry) => entry.action);
    expect(actions).toContain('Open Search');
    expect(actions).toContain('Quit NovelSummary');
    expect(actions).toContain('Previous chapter');
    expect(actions).toContain('Next chapter');
    expect(actions).toContain('Close the reader');
    // Ctrl+K entry uses the Ctrl modifier label consistently.
    const openSearch = entries.find((entry) => entry.action === 'Open Search');
    expect(openSearch?.keys).toEqual(['Ctrl', 'K']);
  });
});
