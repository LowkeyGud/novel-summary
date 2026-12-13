/**
 * useAutoScroll — hands-free continuous scrolling for the reader.
 *
 * A requestAnimationFrame loop scrolls the container by `speed` pixels per
 * second (1–200). Any wheel/touch/pointer interaction or the toggle key
 * stops it — the reader must never fight the user. Runs while the reader is
 * open; the host decides when to start/stop (shortcut, toolbar button, TTS
 * completion).
 */

import { useCallback, useEffect, useRef, useState } from 'react';

export interface AutoScrollController {
  active: boolean;
  speed: number;
  setSpeed: (pxPerSecond: number) => void;
  start: () => void;
  stop: () => void;
  toggle: () => void;
}

const MIN_SPEED = 8;
const MAX_SPEED = 200;

export function useAutoScroll(
  containerRef: React.RefObject<HTMLElement | null>,
  initialSpeed = 40,
): AutoScrollController {
  const [active, setActive] = useState(false);
  const [speed, setSpeed] = useState(Math.min(MAX_SPEED, Math.max(MIN_SPEED, initialSpeed)));
  const speedRef = useRef(speed);
  speedRef.current = speed;
  const rafRef = useRef<number | null>(null);
  const lastTsRef = useRef<number | null>(null);

  const stop = useCallback(() => {
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    lastTsRef.current = null;
    setActive(false);
  }, []);

  const tick = useCallback(
    (ts: number) => {
      const el = containerRef.current;
      if (el === null) {
        stop();
        return;
      }
      const last = lastTsRef.current;
      lastTsRef.current = ts;
      if (last !== null) {
        const dt = Math.min(0.1, (ts - last) / 1000);
        const maxScroll = el.scrollHeight - el.clientHeight;
        if (maxScroll <= 0 || el.scrollTop >= maxScroll - 0.5) {
          stop(); // reached the end — do not wrap or bounce
          return;
        }
        el.scrollTop += speedRef.current * dt;
      }
      rafRef.current = window.requestAnimationFrame(tick);
    },
    [containerRef, stop],
  );

  const start = useCallback(() => {
    if (rafRef.current !== null) return;
    lastTsRef.current = null;
    setActive(true);
    rafRef.current = window.requestAnimationFrame(tick);
  }, [tick]);

  const toggle = useCallback(() => {
    if (rafRef.current !== null) stop();
    else start();
  }, [start, stop]);

  // Any user interaction cancels the auto-scroll (the reader must never
  // fight the user's hand) — EXCEPT the auto-scroll controls themselves.
  // The toolbar toggle and the status-bar speed slider fire `pointerdown`
  // before their own handler, so without this exemption the toggle
  // restarted instead of stopping and the slider cancelled the scroll it
  // was adjusting.
  useEffect(() => {
    if (!active) return;
    const cancel = (event: Event) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest?.('[data-autoscroll-control]')) return;
      stop();
    };
    window.addEventListener('wheel', cancel, { passive: true });
    window.addEventListener('touchmove', cancel, { passive: true });
    window.addEventListener('pointerdown', cancel);
    return () => {
      window.removeEventListener('wheel', cancel);
      window.removeEventListener('touchmove', cancel);
      window.removeEventListener('pointerdown', cancel);
    };
  }, [active, stop]);

  useEffect(() => stop, [stop]);

  return { active, speed, setSpeed, start, stop, toggle };
}
