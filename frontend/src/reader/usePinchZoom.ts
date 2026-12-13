/**
 * usePinchZoom — OPTICAL zoom for one reader pane.
 *
 * Different from page zoom on purpose: this magnifies the rendered text with
 * a CSS transform, so lines do NOT reflow. That is what "pinch to zoom" means
 * in a reading app (you inspect a passage), and it is why it is scoped to the
 * pane rather than the whole app.
 *
 * Inputs:
 *   - trackpad pinch / Ctrl+wheel over the pane (Chromium reports a pinch as
 *     wheel + ctrlKey on Windows precision touchpads),
 *   - two-pointer touch pinch,
 *   - Alt+wheel for a plain mouse.
 *
 * The wheel listener is attached NATIVELY with `{ passive: false }`: React
 * registers wheel handlers as passive at the root, where `preventDefault()`
 * is a no-op — the page would scroll while zooming.
 *
 * The transform lives on the pane's inner `.reader__body` (see reader.css),
 * driven by custom properties, so React never re-renders per wheel tick.
 * `scale` state is exposed because the selection menu must divide mouse
 * coordinates by it.
 */

import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';

export const PINCH_MIN = 1;
export const PINCH_MAX = 3;

interface Transform {
  scale: number;
  x: number;
  y: number;
}

const IDENTITY: Transform = { scale: 1, x: 0, y: 0 };

function clampTranslation(state: Transform, width: number, height: number): Transform {
  // Keep the magnified content covering the viewport: you can never drag the
  // text out of view and end up staring at empty paper.
  const minX = Math.min(0, width - width * state.scale);
  const minY = Math.min(0, height - height * state.scale);
  return {
    scale: state.scale,
    x: Math.max(minX, Math.min(0, state.x)),
    y: Math.max(minY, Math.min(0, state.y)),
  };
}

export interface PinchZoomController {
  /** Current magnification (1 = untouched). */
  scale: number;
  /** True while zoomed in (drives the "1:1" chip). */
  zoomed: boolean;
  reset: () => void;
}

export function usePinchZoom(
  scrollerRef: RefObject<HTMLElement | null>,
  enabled: boolean,
  /** Identity of the zoomed surface (view mode / chapter) — changing it resets. */
  resetKey?: string | number,
): PinchZoomController {
  const [transform, setTransform] = useState<Transform>(IDENTITY);
  const transformRef = useRef<Transform>(IDENTITY);

  const apply = useCallback((next: Transform) => {
    const element = scrollerRef.current;
    let value = next;
    if (element !== null) {
      value = clampTranslation(next, element.clientWidth, element.clientHeight);
    }
    if (Math.abs(value.scale - 1) < 0.01) value = IDENTITY;
    transformRef.current = value;
    setTransform(value);
    if (element !== null) {
      element.style.setProperty('--reader-zoom-scale', String(value.scale));
      element.style.setProperty('--reader-zoom-x', `${value.x}px`);
      element.style.setProperty('--reader-zoom-y', `${value.y}px`);
      element.dataset.zoomed = value.scale > 1.01 ? 'true' : 'false';
    }
  }, [scrollerRef]);

  const reset = useCallback(() => apply(IDENTITY), [apply]);

  /** Zoom by a factor, keeping the point (px, py) fixed on screen. */
  const zoomAround = useCallback(
    (factor: number, px: number, py: number) => {
      const current = transformRef.current;
      const nextScale = Math.min(PINCH_MAX, Math.max(PINCH_MIN, current.scale * factor));
      if (Math.abs(nextScale - current.scale) < 0.001) return;
      const ratio = nextScale / current.scale;
      apply({
        scale: nextScale,
        x: px - (px - current.x) * ratio,
        y: py - (py - current.y) * ratio,
      });
    },
    [apply],
  );

  // Reset when the pane/chapter identity changes or zoom is disabled.
  useEffect(() => {
    if (!enabled) return;
    reset();
  }, [enabled, reset, resetKey]);

  useEffect(() => {
    const element = scrollerRef.current;
    if (element === null || !enabled) return;

    function localPoint(clientX: number, clientY: number) {
      const rect = element!.getBoundingClientRect();
      return { x: clientX - rect.left, y: clientY - rect.top };
    }

    function onWheel(event: WheelEvent) {
      const pinch = event.ctrlKey;
      const altZoom = event.altKey && !event.metaKey;
      if (!pinch && !altZoom) return; // ordinary two-finger scroll
      event.preventDefault();
      event.stopPropagation();
      const point = localPoint(event.clientX, event.clientY);
      const factor = Math.exp(-event.deltaY * (pinch ? 0.0025 : 0.0015));
      zoomAround(factor, point.x, point.y);
    }

    // Two-pointer pinch (touch screens). Pointer events give us stable ids.
    const active = new Map<number, { x: number; y: number }>();
    let startDistance = 0;
    let startScale = 1;
    let startCenter = { x: 0, y: 0 };

    function distance(a: { x: number; y: number }, b: { x: number; y: number }) {
      return Math.hypot(a.x - b.x, a.y - b.y);
    }

    function onPointerDown(event: PointerEvent) {
      if (event.pointerType !== 'touch') return;
      active.set(event.pointerId, { x: event.clientX, y: event.clientY });
      if (active.size === 2) {
        const [a, b] = [...active.values()];
        startDistance = Math.max(1, distance(a, b));
        startScale = transformRef.current.scale;
        const rect = element!.getBoundingClientRect();
        startCenter = {
          x: (a.x + b.x) / 2 - rect.left,
          y: (a.y + b.y) / 2 - rect.top,
        };
      }
    }

    function onPointerMove(event: PointerEvent) {
      if (!active.has(event.pointerId)) return;
      active.set(event.pointerId, { x: event.clientX, y: event.clientY });
      if (active.size !== 2) return;
      event.preventDefault();
      const [a, b] = [...active.values()];
      const factor = distance(a, b) / startDistance;
      const targetScale = Math.min(PINCH_MAX, Math.max(PINCH_MIN, startScale * factor));
      const current = transformRef.current;
      if (Math.abs(targetScale - current.scale) < 0.001) return;
      const ratio = targetScale / current.scale;
      apply({
        scale: targetScale,
        x: startCenter.x - (startCenter.x - current.x) * ratio,
        y: startCenter.y - (startCenter.y - current.y) * ratio,
      });
    }

    function releasePointer(event: PointerEvent) {
      active.delete(event.pointerId);
      if (active.size < 2) startDistance = 0;
    }

    element.addEventListener('wheel', onWheel, { passive: false });
    element.addEventListener('pointerdown', onPointerDown);
    element.addEventListener('pointermove', onPointerMove, { passive: false });
    element.addEventListener('pointerup', releasePointer);
    element.addEventListener('pointercancel', releasePointer);
    return () => {
      element.removeEventListener('wheel', onWheel);
      element.removeEventListener('pointerdown', onPointerDown);
      element.removeEventListener('pointermove', onPointerMove);
      element.removeEventListener('pointerup', releasePointer);
      element.removeEventListener('pointercancel', releasePointer);
      element.style.removeProperty('--reader-zoom-scale');
      element.style.removeProperty('--reader-zoom-x');
      element.style.removeProperty('--reader-zoom-y');
      delete element.dataset.zoomed;
    };
  }, [apply, enabled, resetKey, scrollerRef, zoomAround]);

  return {
    scale: transform.scale,
    zoomed: transform.scale > 1.01,
    reset,
  };
}
