import { describe, expect, it, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import {
  resetOverlayManager,
  useOverlayManager,
  type ReaderOverlayId,
} from '../useOverlayManager';

const PANELS: ReaderOverlayId[] = ['toc', 'settings', 'annotations', 'stats'];

describe('Bug 3: central overlay stack', () => {
  beforeEach(() => resetOverlayManager());

  it('keeps full-screen panels mutually exclusive', () => {
    const { result } = renderHook(() => useOverlayManager());
    for (const id of PANELS) {
      act(() => result.current.openOverlay(id));
      expect(result.current.activeOverlay).toBe(id);
      for (const other of PANELS) {
        expect(result.current.isOpen(other)).toBe(other === id);
      }
    }
  });

  it('stacks anchored overlays above a panel in priority order', () => {
    const { result } = renderHook(() => useOverlayManager());
    act(() => result.current.openOverlay('settings'));
    act(() => result.current.openOverlay('dictionary'));
    act(() => result.current.openOverlay('highlight'));
    act(() => result.current.openOverlay('note'));

    expect(result.current.hasOverlays()).toBe(true);
    expect(result.current.activeOverlay).toBe('note');
    // Opening an anchored overlay must not evict the panel underneath.
    expect(result.current.isOpen('settings')).toBe(true);
    expect(result.current.isOpen('dictionary')).toBe(true);
  });

  it('closes the topmost overlay on Escape in strict priority order', () => {
    const { result } = renderHook(() => useOverlayManager());
    act(() => result.current.openOverlay('settings'));
    act(() => result.current.openOverlay('dictionary'));
    act(() => result.current.openOverlay('highlight'));
    act(() => result.current.openOverlay('note'));

    const escape = () =>
      act(() => {
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
      });

    escape();
    expect(result.current.isOpen('note')).toBe(false);
    expect(result.current.activeOverlay).toBe('highlight');

    escape();
    expect(result.current.isOpen('highlight')).toBe(false);
    expect(result.current.activeOverlay).toBe('dictionary');

    escape();
    expect(result.current.isOpen('dictionary')).toBe(false);
    expect(result.current.activeOverlay).toBe('settings');

    // The last Escape closes the panel — and only now may the reader close.
    escape();
    expect(result.current.activeOverlay).toBeNull();
  });

  it('does not swallow Escape when nothing is open', () => {
    const { result } = renderHook(() => useOverlayManager());
    expect(result.current.activeOverlay).toBeNull();
    const event = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true });
    act(() => {
      window.dispatchEvent(event);
    });
    expect(event.defaultPrevented).toBe(false);
  });

  it('consumes the first tap when an overlay is open without side effects', () => {
    const { result } = renderHook(() => useOverlayManager());
    act(() => result.current.openOverlay('settings'));
    let consumed = false;
    act(() => {
      consumed = result.current.consumeTapIfOpen();
    });
    expect(consumed).toBe(true);
    expect(result.current.activeOverlay).toBeNull();
  });

  it('toggles a single overlay open and closed', () => {
    const { result } = renderHook(() => useOverlayManager());
    act(() => result.current.toggleOverlay('toc'));
    expect(result.current.isOpen('toc')).toBe(true);
    act(() => result.current.toggleOverlay('toc'));
    expect(result.current.isOpen('toc')).toBe(false);
  });
});
