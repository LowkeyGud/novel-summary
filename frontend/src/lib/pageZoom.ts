/**
 * pageZoom — app-wide LAYOUT zoom (Ctrl +/-/0 and Ctrl+wheel).
 *
 * This is the "everything gets bigger and the layout reflows" zoom, as
 * opposed to the reader's optical pinch (which magnifies without reflow).
 *
 * Inside the Tauri shell it uses the WebView2 zoom factor via
 * `getCurrentWebview().setZoom()` (permission:
 * `core:webview:allow-set-webview-zoom`). In a plain browser (vite dev) it
 * falls back to CSS `zoom` on <html>, which Chromium implements with real
 * reflow too.
 *
 * `zoomHotkeysEnabled` is set to false in tauri.conf.json on purpose: WebView2
 * would otherwise apply its OWN Ctrl+wheel zoom on top of ours, doubling the
 * step. We own the gesture.
 */

import { useEffect, useRef, useState } from 'react';

export const PAGE_ZOOM_KEY = 'ns.app.page-zoom';
export const PAGE_ZOOM_MIN = 0.5;
export const PAGE_ZOOM_MAX = 2;
export const PAGE_ZOOM_STEP = 0.1;

/** Clamp + round to one decimal so the stored value is stable. */
export function clampPageZoom(value: number): number {
  if (!Number.isFinite(value)) return 1;
  const clamped = Math.min(PAGE_ZOOM_MAX, Math.max(PAGE_ZOOM_MIN, value));
  return Math.round(clamped * 10) / 10;
}

export function loadPageZoom(): number {
  try {
    const raw = window.localStorage.getItem(PAGE_ZOOM_KEY);
    if (raw === null) return 1;
    return clampPageZoom(Number.parseFloat(raw));
  } catch {
    return 1;
  }
}

export function savePageZoom(value: number): void {
  try {
    window.localStorage.setItem(PAGE_ZOOM_KEY, String(value));
  } catch {
    // Persistence is best-effort — the session zoom still applies.
  }
}

function isTauri(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;
}

/** Apply a zoom factor to whichever engine is hosting the app. */
export async function applyPageZoom(factor: number): Promise<void> {
  const value = clampPageZoom(factor);
  if (isTauri()) {
    try {
      const { getCurrentWebview } = await import('@tauri-apps/api/webview');
      await getCurrentWebview().setZoom(value);
      return;
    } catch (err) {
      // Missing permission in a release build, or a webview without zoom
      // support. CSS zoom is the documented fallback; log once, never throw
      // into the app shell.
      console.warn('applyPageZoom: webview zoom unavailable, using CSS zoom', err);
    }
  }
  try {
    document.documentElement.style.zoom = String(value);
  } catch {
    // Nothing else to try — the app stays usable at 100%.
  }
}

export interface PageZoomController {
  zoom: number;
  setZoom: (value: number) => void;
  zoomIn: () => void;
  zoomOut: () => void;
  reset: () => void;
}

/**
 * App-level page zoom: restores the stored factor on mount, keeps Ctrl +/-/0
 * bound, and applies Ctrl+wheel that was NOT already handled by a child (the
 * reader's optical pinch calls preventDefault, which we honour).
 */
export function usePageZoom(): PageZoomController {
  const [zoom, setZoomState] = useState<number>(() => loadPageZoom());
  // The window listeners bind once; they must read the CURRENT factor, not
  // the value captured on the first render.
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;

  useEffect(() => {
    void applyPageZoom(zoom);
    // Programmatic apply on mount + whenever the factor changes.
    // (savePageZoom runs in setZoom, not here, to avoid writing on mount.)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [zoom]);

  function commit(next: number) {
    const value = clampPageZoom(next);
    setZoomState(value);
    savePageZoom(value);
  }

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
      const key = event.key;
      if (key === '+' || key === '=') {
        event.preventDefault();
        commit(zoomRef.current + PAGE_ZOOM_STEP);
      } else if (key === '-' || key === '_') {
        event.preventDefault();
        commit(zoomRef.current - PAGE_ZOOM_STEP);
      } else if (key === '0') {
        event.preventDefault();
        commit(1);
      }
    }
    function onWheel(event: WheelEvent) {
      if (!(event.ctrlKey || event.metaKey)) return;
      // The reader consumed this wheel for optical pinch.
      if (event.defaultPrevented) return;
      event.preventDefault();
      const direction = event.deltaY < 0 ? 1 : -1;
      commit(zoomRef.current + direction * PAGE_ZOOM_STEP);
    }
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('wheel', onWheel, { passive: false });
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('wheel', onWheel);
    };
    // `commit` closes over setZoomState only, which is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return {
    zoom,
    setZoom: commit,
    zoomIn: () => commit(zoom + PAGE_ZOOM_STEP),
    zoomOut: () => commit(zoom - PAGE_ZOOM_STEP),
    reset: () => commit(1),
  };
}
