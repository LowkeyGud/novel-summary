import { describe, expect, it, beforeEach } from 'vitest';
import {
  loadCanonicalPosition,
  mapPositionToPane,
  saveCanonicalPosition,
  type CanonicalPosition,
} from '../readingPosition';

describe('Bug 2: Canonical reading position', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('property: random mode cycling returns within 1 paragraph of the start', () => {
    const summaryCount = 20;
    const originalCount = 40;
    const modes: Array<'summary' | 'original'> = ['summary', 'original'];

    for (let trial = 0; trial < 30; trial++) {
      const startIdx = trial % summaryCount;
      let current: CanonicalPosition = {
        chapterId: 1,
        paragraphIdx: startIdx,
        charOffset: 0,
        fraction: startIdx / (summaryCount - 1),
        sourcePane: 'summary',
        ts: Date.now(),
      };

      // Randomly cycle panes 6 times, ending back on 'summary'
      for (let step = 0; step < 5; step++) {
        const nextPane = modes[(trial + step) % 2];
        const srcCount = current.sourcePane === 'summary' ? summaryCount : originalCount;
        const dstCount = nextPane === 'summary' ? summaryCount : originalCount;
        const mapped = mapPositionToPane(current, nextPane, srcCount, dstCount);
        current = {
          ...current,
          paragraphIdx: mapped.paragraphIdx,
          fraction: mapped.fraction,
          sourcePane: nextPane,
        };
      }

      const finalMapped = mapPositionToPane(
        current,
        'summary',
        current.sourcePane === 'summary' ? summaryCount : originalCount,
        summaryCount,
      );
      expect(Math.abs(finalMapped.paragraphIdx - startIdx)).toBeLessThanOrEqual(1);
    }
  });

  it('persists and restores canonical position across restarts', () => {
    const pos: CanonicalPosition = {
      chapterId: 42,
      paragraphIdx: 7,
      charOffset: 12,
      fraction: 0.35,
      sourcePane: 'original',
      ts: 123456789,
    };
    saveCanonicalPosition(10, 42, pos);
    expect(loadCanonicalPosition(10, 42)).toEqual(pos);
  });
});
