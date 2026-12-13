/**
 * useOverlayManager — the ONE overlay stack for the reader.
 *
 * Why a module-level store instead of per-hook state: the selection menu,
 * the inline note editor and the dictionary popover live in different
 * components than the drawers/settings they must coordinate with. A hook-local
 * state could not see them, which is how Escape ended up closing the whole
 * reader from under an open menu (and doing nothing at all over the
 * dictionary / note editor).
 *
 * Stack rules:
 * - Panels (TOC, settings, annotations, stats, …) are mutually exclusive.
 * - Anchored overlays (note editor, selection menu, dictionary) stack above
 *   them, in that priority order: note → highlight → dictionary → panel.
 * - One Escape handler (window capture) closes the topmost overlay and stops
 *   propagation, so `closeReader` only runs when nothing else is open.
 * - Closing an overlay returns focus to whatever opened it (the toolbar
 *   button, the highlighted passage, …).
 */

import { useSyncExternalStore } from 'react';

export type ReaderOverlayId =
  | 'toc'
  | 'settings'
  | 'annotations'
  | 'search'
  | 'tts'
  | 'stats'
  | 'dictionary'
  | 'notes'
  | 'catchup'
  | 'profiles'
  | 'highlight'
  | 'note';

export interface OverlayManager {
  /** Topmost open overlay (highest priority), or null. */
  activeOverlay: ReaderOverlayId | null;
  openOverlay: (id: ReaderOverlayId, trigger?: HTMLElement | null) => void;
  closeOverlay: (id?: ReaderOverlayId) => void;
  toggleOverlay: (id: ReaderOverlayId) => void;
  isOpen: (id: ReaderOverlayId) => boolean;
  /** True while any reader overlay is open — gates the reader shortcuts. */
  hasOverlays: () => boolean;
  /** Returns true if a tap was consumed to close an open overlay. */
  consumeTapIfOpen: () => boolean;
}

/** Full-screen surfaces that never coexist with each other. */
const PANELS: readonly ReaderOverlayId[] = [
  'toc',
  'settings',
  'annotations',
  'stats',
  'search',
  'tts',
  'catchup',
  'profiles',
  'notes',
];

/** Deterministic dismissal order — the first open entry is the topmost. */
const PRIORITY: readonly ReaderOverlayId[] = [
  'note',
  'highlight',
  'dictionary',
  'toc',
  'settings',
  'annotations',
  'stats',
  'search',
  'tts',
  'catchup',
  'profiles',
  'notes',
];

const OVERLAY_TARGET_SELECTOR = '[data-reader-overlay]';
/** A tap that closed an overlay must not also flip a page. */
const DISMISS_TAP_WINDOW_MS = 400;

let openStack: ReaderOverlayId[] = [];
const triggers = new Map<ReaderOverlayId, HTMLElement | null>();
const listeners = new Set<() => void>();
let installed = false;
let dismissedTapAt = 0;
/** Memoised snapshot: useSyncExternalStore needs a stable value. */
let snapshot: ReaderOverlayId | null = null;

function priorityOf(id: ReaderOverlayId): number {
  const index = PRIORITY.indexOf(id);
  return index === -1 ? PRIORITY.length : index;
}

function topOverlay(): ReaderOverlayId | null {
  let top: ReaderOverlayId | null = null;
  for (const id of openStack) {
    if (top === null || priorityOf(id) < priorityOf(top)) top = id;
  }
  return top;
}

function emit(): void {
  snapshot = topOverlay();
  for (const listener of listeners) listener();
}

function isPanel(id: ReaderOverlayId): boolean {
  return PANELS.includes(id);
}

/** Return focus to the element that opened the overlay (if it still exists). */
function restoreFocus(id: ReaderOverlayId): void {
  const trigger = triggers.get(id) ?? null;
  triggers.delete(id);
  if (trigger === null || !trigger.isConnected) return;
  const active = document.activeElement;
  // Don't steal focus if the user already moved it somewhere meaningful.
  if (
    active instanceof HTMLElement &&
    active !== document.body &&
    active !== trigger &&
    active.closest(OVERLAY_TARGET_SELECTOR) === null &&
    active.closest('.reader-selection-menu') === null
  ) {
    return;
  }
  trigger.focus({ preventScroll: true });
}

function openOverlay(id: ReaderOverlayId, trigger?: HTMLElement | null): void {
  const active = document.activeElement;
  const owner =
    trigger ??
    (active instanceof HTMLElement && active.closest(OVERLAY_TARGET_SELECTOR) === null
      ? active
      : null);
  triggers.set(id, owner);

  const keep = openStack.filter(
    (existing) => existing !== id && !(isPanel(id) && isPanel(existing)),
  );
  keep.push(id);
  openStack = keep;
  emit();
}

function closeOverlay(id?: ReaderOverlayId): void {
  const target = id ?? topOverlay();
  if (target === null || !openStack.includes(target)) return;
  openStack = openStack.filter((existing) => existing !== target);
  emit();
  restoreFocus(target);
}

function toggleOverlay(id: ReaderOverlayId): void {
  if (openStack.includes(id)) closeOverlay(id);
  else openOverlay(id);
}

function isOverlayOpen(id: ReaderOverlayId): boolean {
  return openStack.includes(id);
}

function hasOpenOverlays(): boolean {
  return openStack.length > 0;
}

function consumeTapIfOpen(): boolean {
  if (openStack.length === 0) return false;
  closeOverlay();
  return true;
}

/**
 * True when a tap or drag just dismissed an overlay, so the pane's tap zones
 * must not treat that same gesture as a page turn.
 */
export function consumeOverlayDismissTap(): boolean {
  if (dismissedTapAt === 0) return false;
  const fresh = Date.now() - dismissedTapAt <= DISMISS_TAP_WINDOW_MS;
  dismissedTapAt = 0;
  return fresh;
}

function onKeyDown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return;
  if (openStack.length === 0) return;
  event.preventDefault();
  event.stopPropagation();
  closeOverlay();
}

function onPointerDown(event: PointerEvent): void {
  if (openStack.length === 0) return;
  const target = event.target as HTMLElement | null;
  if (target === null) return;
  // Clicks inside an overlay, the anchored menu, or on the scrim keep their
  // own dismissal behaviour.
  if (target.closest(OVERLAY_TARGET_SELECTOR)) return;
  if (target.closest('.reader-selection-menu')) return;
  if (target.closest('.reader-scrim')) return;

  const selection = window.getSelection()?.toString().trim() ?? '';
  // Looking a word up must survive the pointerdown that follows the selection.
  if (selection.length > 0 && topOverlay() === 'dictionary') return;

  if (!target.closest('.reader-pane')) return;
  dismissedTapAt = Date.now();
  closeOverlay();
  event.stopPropagation();
}

function installListeners(): void {
  if (installed) return;
  if (typeof window === 'undefined') return;
  installed = true;
  window.addEventListener('keydown', onKeyDown, true);
  window.addEventListener('pointerdown', onPointerDown, true);
}

function subscribe(listener: () => void): () => void {
  installListeners();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getSnapshot(): ReaderOverlayId | null {
  return snapshot;
}

/** Clear the stack (test teardown — the reader never needs this at runtime). */
export function resetOverlayManager(): void {
  openStack = [];
  triggers.clear();
  dismissedTapAt = 0;
  emit();
}

export function useOverlayManager(): OverlayManager {
  const activeOverlay = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);

  return {
    activeOverlay,
    openOverlay,
    closeOverlay,
    toggleOverlay,
    isOpen: isOverlayOpen,
    hasOverlays: hasOpenOverlays,
    consumeTapIfOpen,
  };
}
