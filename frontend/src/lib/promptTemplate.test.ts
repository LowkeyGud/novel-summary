import { describe, expect, it } from 'vitest';
import { checkTemplateDraft, formatPresetStat, summarizeCompare } from './promptTemplate';

describe('checkTemplateDraft', () => {
  it('accepts a template with the chapter body and index', () => {
    const result = checkTemplateDraft('Summarize chapter {index} "{title}".\n\n{text}');
    expect(result.ok).toBe(true);
    expect(result.warnings).toEqual([]);
    expect(result.unknownVariables).toEqual([]);
  });

  it('flags unknown variables but tolerates a missing {text}', () => {
    const result = checkTemplateDraft('Summarize {chapter} in {tone}');
    expect(result.ok).toBe(false);
    expect(result.unknownVariables).toEqual(['chapter', 'tone']);
    expect(result.warnings[0]).toContain('appended automatically');
    expect(result.warnings[1]).toContain('{index}');
  });

  it('rejects an empty template', () => {
    expect(checkTemplateDraft('   ').ok).toBe(false);
  });
});

describe('formatPresetStat', () => {
  it('renders counts and a rounded score', () => {
    expect(
      formatPresetStat({ label: 'Brief', chapters: 1, up: 3, down: 1, score: 0.625 }),
    ).toBe('Brief · 1 chapter · 👍 3 👎 1 · 63%');
  });

  it('says "no votes yet" when nobody rated', () => {
    expect(
      formatPresetStat({ label: 'Detailed', chapters: 0, up: 0, down: 0, score: 0.5 }),
    ).toContain('no votes yet');
  });
});

describe('summarizeCompare', () => {
  it('trims both sides and detects identical text', () => {
    expect(summarizeCompare('  same  ', 'same')).toEqual({
      current: 'same',
      version: 'same',
      identical: true,
    });
  });

  it('treats a missing current summary as empty', () => {
    const result = summarizeCompare(null, 'stored');
    expect(result.current).toBe('');
    expect(result.identical).toBe(false);
  });
});
