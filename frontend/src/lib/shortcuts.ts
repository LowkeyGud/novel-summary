/**
 * Keyboard shortcuts (Phase 4-C).
 *
 * Two window-level keydown hooks — the app shell's global shortcuts
 * (Ctrl+K opens Search, Ctrl+Q quits) and the Summary Reader's chapter
 * navigation (ArrowLeft/ArrowRight, Esc closes). Both were previously
 * focus-dependent; window-level listeners keep them working no matter
 * which element inside the app currently holds focus.
 *
 * Guards shared by both hooks:
 *  - a Radix dialog / select popover owns the keyboard while open, so its
 *    Esc (dialog close) and arrow keys (menu focus) must not be stolen;
 *  - text-entry targets keep their own arrow-key behavior (caret moves).
 *
 * SHORTCUT_GROUPS below is the single source of truth for the
 * "Keyboard shortcuts" cheatsheet rendered in Settings.
 */

import { useEffect, useRef } from 'react';
import {
  DEFAULT_SETTINGS,
  READER_ACTION_LABELS,
  type ReaderAction,
} from '../reader/readerSettings';

/** Keys the user must hold for the app-level shortcuts (platform-agnostic). */
export const SHORTCUT_MODIFIER_LABEL = 'Ctrl';

// --- Shared guards ---------------------------------------------------------

const TEXT_ENTRY_TAGS = new Set(['INPUT', 'TEXTAREA', 'SELECT']);

/** True when the keypress should keep its native text-editing meaning. */
export function isTextEntryTarget(element: EventTarget | null): boolean {
  if (!(element instanceof HTMLElement)) return false;
  return TEXT_ENTRY_TAGS.has(element.tagName) || element.isContentEditable;
}

/**
 * Any transient overlay that owns the keyboard while open. Radix dialogs
 * render [role="dialog"]; Radix Select popovers render [role="listbox"]
 * inside a [data-radix-popper-content-wrapper] (its Esc/arrow handling
 * must win over ours). The reader's text-selection menu is a toolbar-styled
 * popover, but it owns Escape just like a dialog — without it, Escape closed
 * the reader from under the menu.
 */
const MODAL_SELECTOR =
  '[role="dialog"], [role="listbox"], [data-radix-popper-content-wrapper], .reader-selection-menu';

/** True while a dialog or select popover is open somewhere in the app. */
export function isModalOpen(): boolean {
  return document.querySelector(MODAL_SELECTOR) !== null;
}

function isCtrlOrMeta(event: KeyboardEvent): boolean {
  return event.ctrlKey || event.metaKey;
}

// --- Global app shortcuts (App shell) --------------------------------------

export interface AppShortcutHandlers {
  /** Open the Search view (Ctrl+K). */
  onOpenSearch: () => void;
  /** Open the Command Palette (Ctrl+Shift+P). */
  onOpenCommandPalette?: () => void;
  /** Open Keyboard Shortcuts cheatsheet (? or Ctrl+/). */
  onOpenShortcuts?: () => void;
  /** Quit the app (Ctrl+Q). */
  onQuit: () => void;
}

/**
 * Window-level Ctrl+K / Ctrl+Shift+P / Ctrl+Q handling for the app shell.
 */
export function useAppShortcuts(handlers: AppShortcutHandlers): void {
  // Keep the newest handlers without re-binding the listener every render.
  const latest = useRef(handlers);
  latest.current = handlers;

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (isCtrlOrMeta(event)) {
        const key = event.key.toLowerCase();
        if (event.shiftKey && key === 'p') {
          event.preventDefault();
          latest.current.onOpenCommandPalette?.();
          return;
        }
        if (key === 'k') {
          if (isModalOpen()) return;
          event.preventDefault();
          latest.current.onOpenSearch();
          return;
        }
        if (key === '/' || key === '?') {
          event.preventDefault();
          latest.current.onOpenShortcuts?.();
          return;
        }
        if (key === 'q') {
          event.preventDefault();
          latest.current.onQuit();
          return;
        }
      } else if (event.key === '?' && !isTextEntryTarget(event.target) && !isModalOpen()) {
        event.preventDefault();
        latest.current.onOpenShortcuts?.();
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
}

/**
 * Ctrl+Q action: close the main window — the shell exits when its only
 * window closes. Dynamic import keeps plain-browser contexts (vite dev
 * without the shell, tests) safe, and the `core:window:allow-close`
 * capability grant in src-tauri/capabilities makes the close() IPC legal.
 */
export async function quitApp(): Promise<void> {
  try {
    const { getCurrentWindow } = await import('@tauri-apps/api/window');
    await getCurrentWindow().close();
  } catch {
    // Not running inside the Tauri shell (or the close was denied) — nothing
    // to quit; swallow instead of crashing the caller of a keyboard handler.
  }
}

// --- Summary Reader shortcuts ----------------------------------------------

export interface ReaderShortcutHandlers {
  /** Close the reader (Esc). */
  onClose: () => void;
  /** Go to the previous chapter (ArrowLeft). */
  onPrevChapter: () => void;
  /** Go to the next chapter (ArrowRight). */
  onNextChapter: () => void;
}

/**
 * Window-level reader navigation, active while the reader panel is mounted.
 * Replaces the panel-scoped onKeyDown handler: with focus on another element
 * (main content, a header button after a click) the panel's own handler
 * never fired. Bounds are the panel's concern — handlers no-op at the ends.
 */
export function useReaderShortcuts(handlers: ReaderShortcutHandlers): void {
  const latest = useRef(handlers);
  latest.current = handlers;

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (isModalOpen()) return;
      if (event.key === 'Escape') {
        latest.current.onClose();
        return;
      }
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      // Never steal caret movement inside inputs, combos like Alt+Arrow
      // (history swipe in some contexts) or Ctrl+Arrow (word jumps).
      if (isTextEntryTarget(event.target)) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      event.preventDefault();
      if (event.key === 'ArrowLeft') {
        latest.current.onPrevChapter();
      } else {
        latest.current.onNextChapter();
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
}

// --- Cheatsheet metadata (Settings) ----------------------------------------

export interface ShortcutEntry {
  /** Key labels, rendered one <kbd> per item, in press order. */
  keys: string[];
  action: string;
}

export interface ShortcutGroup {
  title: string;
  shortcuts: ShortcutEntry[];
}

/** Key labels that read better as glyphs than as key names. */
const KEY_DISPLAY: Record<string, string> = {
  ArrowLeft: '←',
  ArrowRight: '→',
  ArrowUp: '↑',
  ArrowDown: '↓',
  Escape: 'Esc',
};

/** Human key list for a stored binding ("shift+ArrowLeft" → ['Shift','←']). */
function shortcutKeys(binding: string): string[] {
  return binding.split('+').map((part) => {
    switch (part.toLowerCase()) {
      case 'ctrl':
        return SHORTCUT_MODIFIER_LABEL;
      case 'meta':
        return 'Meta';
      case 'alt':
        return 'Alt';
      case 'shift':
        return 'Shift';
      default:
        return KEY_DISPLAY[part] ?? (part.length === 1 ? part.toUpperCase() : part);
    }
  });
}

/** Cheatsheet order: navigation, panes, display, reading aids, read aloud. */
const READER_SHORTCUT_ORDER: ReaderAction[] = [
  'prevChapter',
  'nextChapter',
  'tableOfContents',
  'chapterSearch',
  'switchPane',
  'cycleMode',
  'togglePaged',
  'swapPanes',
  'settingsPanel',
  'fullscreen',
  'autoScroll',
  'annotations',
  'statsModal',
  'bookmark',
  'ttsPlayPause',
  'ttsPrevSentence',
  'ttsNextSentence',
  'reSummarize',
  'closeReader',
];

/** Single source of truth for the Settings & Cheatsheet "Keyboard shortcuts". */
export const SHORTCUT_GROUPS: ShortcutGroup[] = [
  {
    title: 'Global',
    shortcuts: [
      { keys: ['Ctrl', 'Shift', 'P'], action: 'Open Command Palette' },
      { keys: ['Ctrl', 'K'], action: 'Open Search' },
      { keys: ['?'], action: 'Open Shortcuts Cheatsheet' },
      { keys: ['Ctrl', '+'], action: 'Zoom in' },
      { keys: ['Ctrl', '-'], action: 'Zoom out' },
      { keys: ['Ctrl', '0'], action: 'Reset zoom' },
      { keys: ['Ctrl', 'Q'], action: 'Quit NovelSummary' },
    ],
  },
  {
    title: 'Command Palette',
    shortcuts: [
      { keys: ['↑', '↓'], action: 'Navigate commands' },
      { keys: ['Enter'], action: 'Execute selected command' },
      { keys: ['Esc'], action: 'Close command palette' },
    ],
  },
  {
    title: 'Summary Reader (defaults, while open)',
    shortcuts: READER_SHORTCUT_ORDER.map((action) => ({
      keys: shortcutKeys(DEFAULT_SETTINGS.shortcuts[action]),
      action: READER_ACTION_LABELS[action],
    })),
  },
  {
    title: 'Reader Settings panel (while open)',
    shortcuts: [
      { keys: ['Ctrl', 'Z'], action: 'Undo the last reader setting change' },
      { keys: ['Esc'], action: 'Close the settings panel' },
    ],
  },
  {
    title: 'Dialogs & Modals',
    shortcuts: [{ keys: ['Esc'], action: 'Close the open dialog' }],
  },
];
