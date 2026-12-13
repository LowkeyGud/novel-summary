import { describe, it, expect } from 'vitest';
import { splitLanes, formatLaneSplit } from './laneSplit';

describe('splitLanes', () => {
  it('splits evenly, remainder to first-selected providers', () => {
    expect(splitLanes(10, ['chatgpt', 'gemini'])).toEqual({ chatgpt: 5, gemini: 5 });
    expect(splitLanes(10, ['a', 'b', 'c'])).toEqual({ a: 4, b: 3, c: 3 });
    expect(splitLanes(3, ['a', 'b', 'c'])).toEqual({ a: 1, b: 1, c: 1 });
  });

  it('gives zero lanes when tabs are fewer than providers', () => {
    expect(splitLanes(2, ['a', 'b', 'c'])).toEqual({ a: 1, b: 1, c: 0 });
    expect(splitLanes(1, ['a', 'b'])).toEqual({ a: 1, b: 0 });
  });

  it('handles single provider and empty selection', () => {
    expect(splitLanes(7, ['a'])).toEqual({ a: 7 });
    expect(splitLanes(10, [])).toEqual({});
  });

  it('dedupes provider ids preserving order', () => {
    expect(splitLanes(10, ['a', 'a', 'b'])).toEqual({ a: 5, b: 5 });
  });
});

describe('formatLaneSplit', () => {
  it('renders per-provider tab counts', () => {
    const text = formatLaneSplit(10, [
      { id: 'chatgpt', name: 'ChatGPT' },
      { id: 'gemini', name: 'Gemini' },
    ]);
    expect(text).toContain('ChatGPT 5 tabs');
    expect(text).toContain('Gemini 5 tabs');
  });
});
