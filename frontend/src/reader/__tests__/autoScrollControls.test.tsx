import { describe, expect, it, beforeEach, afterEach, vi } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useAutoScroll } from '../useAutoScroll';

function makeScroller(): HTMLElement {
  const el = document.createElement('div');
  Object.defineProperty(el, 'scrollHeight', { value: 5000, configurable: true });
  Object.defineProperty(el, 'clientHeight', { value: 500, configurable: true });
  return el;
}

describe('auto-scroll controls', () => {
  beforeEach(() => {
    vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(1);
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('keeps scrolling when the toolbar toggle / speed slider are pressed', () => {
    const { result } = renderHook(() => useAutoScroll({ current: makeScroller() }, 40));
    act(() => result.current.start());
    expect(result.current.active).toBe(true);

    const control = document.createElement('button');
    control.setAttribute('data-autoscroll-control', '');
    document.body.appendChild(control);
    act(() => {
      control.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
    });
    // The control itself must not cancel the scroll it is about to toggle.
    expect(result.current.active).toBe(true);
    document.body.removeChild(control);

    // Anywhere else still stops it, so the reader never fights the user.
    act(() => {
      window.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
    });
    expect(result.current.active).toBe(false);
  });
});
