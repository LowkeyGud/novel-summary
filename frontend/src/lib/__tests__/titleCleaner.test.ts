import { describe, expect, it } from 'vitest';
import { cleanDisplayTitle, parseTitleChapterNumber } from '../titleCleaner';

describe('cleanDisplayTitle', () => {
  it.each([
    [
      'Read Nine Star Hegemon Body Arts Online Free',
      1,
      'Chapter 1',
    ],
    [
      'Read Nine Star Hegemon Body Arts Online Free - Chapter 1: Fengxing',
      1,
      'Chapter 1: Fengxing',
    ],
    [
      'Chapter 2023: The Endless Void - NovelFull',
      2034,
      'Chapter 2023: The Endless Void',
    ],
    [
      'Chapter 45 | ReadNovelFull',
      45,
      'Chapter 45',
    ],
    [
      'Chapter 12 - Chapter 12: Awakening',
      12,
      'Chapter 12: Awakening',
    ],
    [
      'Ch. 7 Ch. 7 The First Step',
      7,
      'Chapter 7: The First Step',
    ],
    [
      '',
      5,
      'Chapter 5',
    ],
    [
      null,
      9,
      'Chapter 9',
    ],
  ])('cleans %j (index %i) -> %j', (raw, idx, expected) => {
    expect(cleanDisplayTitle(raw, idx)).toBe(expected);
  });
});

describe('parseTitleChapterNumber', () => {
  it('parses chapter number from title', () => {
    expect(parseTitleChapterNumber('Chapter 2023: The Endless Void')).toBe(2023);
    expect(parseTitleChapterNumber('Ch. 42 - Awakening')).toBe(42);
    expect(parseTitleChapterNumber('Prologue')).toBeNull();
    expect(parseTitleChapterNumber(null)).toBeNull();
  });
});
