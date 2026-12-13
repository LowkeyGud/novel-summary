/**
 * Reader module tests — pure logic and Reader v2 feature testing.
 */

import { describe, expect, it, vi } from 'vitest';
import { splitSentences, splitSentencesFromChunks, estimateReadingTime, countWords } from '../textUtils';
import { collectTextChunks } from '../highlightDom';
import {
  PANE_THEME_COLORS,
  bindingMatches,
  bindingFromEvent,
  contrastPair,
  formatBinding,
  evaluateContrast,
  findShortcutConflict,
  loadNovelOverrides,
  saveNovelOverrides,
} from '../readerSettings';
import { filterChapters } from '../ReaderTocDrawer';
import { bionicWord, formatBionicHtml } from '../bionicReading';
import { renderNoteMarkdown, exportAnnotationsToMarkdown } from '../markdownUtils';
import {
  calculateStreaks,
  getPastDaysData,
  recordReadingSeconds,
  recordChapterCompleted,
  READING_STATS_KEY,
} from '../readingStats';
import type { Chapter, ReaderAnnotation } from '../../../../contracts/entities';

describe('splitSentences', () => {
  it('splits on terminators followed by whitespace', () => {
    const text = 'First sentence. Second one! Third?';
    const segments = splitSentences(text);
    expect(segments.map((s) => s.text.trim())).toEqual(['First sentence.', 'Second one!', 'Third?']);
    expect(segments[1].start).toBeGreaterThan(segments[0].start);
    expect(segments[2].end).toBeLessThanOrEqual(text.length);
  });

  it('keeps abbreviations together (Dr. does not end a sentence)', () => {
    const segments = splitSentences('Dr. Smith arrived. Then left.');
    const joined = segments.map((s) => s.text).join('');
    expect(joined).toContain('Dr. Smith arrived.');
  });

  it('handles quotes after terminators', () => {
    const segments = splitSentences('"Stop!" she said. Then ran.');
    expect(segments.length).toBeGreaterThanOrEqual(2);
    expect(segments[0].text).toContain('Stop!"');
  });

  it('returns one segment when no terminator exists', () => {
    expect(splitSentences('a single trailing fragment').length).toBe(1);
  });
});

describe('collectTextChunks', () => {
  it('chunks concatenate byte-identically to textContent (anchor invariant)', () => {
    const div = document.createElement('div');
    div.innerHTML =
      '<p>One two.</p><p>Three <b>bold</b> four.<br />Five.</p><p>Six</p><!-- c -->';
    const chunks = collectTextChunks(div);
    expect(chunks.map((c) => c.text).join('')).toBe(div.textContent);

    let expected = 0;
    for (const chunk of chunks) {
      expect(chunk.start).toBe(expected);
      expected += chunk.text.length;
    }
    expect(expected).toBe(div.textContent?.length ?? 0);
  });

  it('breaks chunks at block boundaries and <br>', () => {
    const div = document.createElement('div');
    div.innerHTML = '<p>Alpha.</p><p>Beta.</p>';
    const chunks = collectTextChunks(div);
    expect(chunks.map((c) => c.text)).toEqual(['Alpha.', 'Beta.']);
    expect(chunks[1].start).toBe('Alpha.'.length);

    const brDiv = document.createElement('div');
    brDiv.innerHTML = '<p>One<br />Two.</p>';
    expect(collectTextChunks(brDiv).map((c) => c.text)).toEqual(['One', 'Two.']);
  });
});

describe('splitSentencesFromChunks', () => {
  it('splits jammed paragraph text (no whitespace after the period)', () => {
    // textContent of "<p>He said.</p><p>Next line began.</p>" jams the
    // paragraphs together: "He said.Next line began." — previously one
    // giant segment.
    const chunks = [
      { start: 0, text: 'He said.' },
      { start: 8, text: 'Next line began.' },
    ];
    const segments = splitSentencesFromChunks(chunks);
    expect(segments.map((s) => s.text)).toEqual(['He said.', 'Next line began.']);
    expect(segments[1].start).toBe(8);
  });

  it('treats a newline as a hard break even without a terminator', () => {
    const chunks = [{ start: 0, text: 'no punctuation here\nnext line.' }];
    const segments = splitSentencesFromChunks(chunks);
    expect(segments.map((s) => s.text)).toEqual(['no punctuation here', 'next line.']);
    expect(segments[1].start).toBe('no punctuation here'.length + 1);
  });

  it('splits CJK prose on 。！？ without whitespace', () => {
    const chunks = [{ start: 0, text: '第一句。第二句！第三句？' }];
    const segments = splitSentencesFromChunks(chunks);
    expect(segments.map((s) => s.text)).toEqual(['第一句。', '第二句！', '第三句？']);
  });

  it('splits over-long segments at clause marks with tiling offsets', () => {
    const clause = 'abcdefghij, '; // 12 chars
    const text = clause.repeat(60); // 720 chars, no sentence terminator
    const segments = splitSentencesFromChunks([{ start: 0, text }]);
    expect(segments.length).toBeGreaterThan(1);
    for (const seg of segments) {
      expect(seg.text.length).toBeLessThanOrEqual(600);
    }
    expect(segments[0].start).toBe(0);
    expect(segments[segments.length - 1].end).toBe(text.length);
    for (let i = 1; i < segments.length; i += 1) {
      expect(segments[i].start).toBe(segments[i - 1].end);
    }
  });

  it('keeps abbreviations intact inside chunks', () => {
    const chunks = [{ start: 0, text: 'Dr. Smith arrived. Then left.' }];
    const segments = splitSentencesFromChunks(chunks);
    expect(segments.map((s) => s.text.trim())).toEqual(['Dr. Smith arrived.', 'Then left.']);
  });
});

describe('reading time', () => {
  it('formats minutes and seconds', () => {
    expect(estimateReadingTime(220, 220)).toBe('≈ 1 min');
    expect(estimateReadingTime(30, 220)).toBe('≈ 8s');
    expect(estimateReadingTime(0, 220)).toBe('');
  });

  it('counts words', () => {
    expect(countWords('one two three')).toBe(3);
    expect(countWords('   ')).toBe(0);
  });
});

describe('keyboard bindings & conflict detection', () => {
  function keyEvent(key: string, mods: Partial<KeyboardEvent> = {}): KeyboardEvent {
    return { key, ctrlKey: false, altKey: false, shiftKey: false, metaKey: false, ...mods } as KeyboardEvent;
  }

  it('matches plain keys case-insensitively', () => {
    expect(bindingMatches(keyEvent('F'), 'f')).toBe(true);
    expect(bindingMatches(keyEvent('ArrowRight'), 'ArrowRight')).toBe(true);
    expect(bindingMatches(keyEvent('F'), 'b')).toBe(false);
  });

  it('requires modifiers exactly', () => {
    expect(bindingMatches(keyEvent('b', { ctrlKey: true }), 'ctrl+b')).toBe(true);
    expect(bindingMatches(keyEvent('b'), 'ctrl+b')).toBe(false);
    expect(bindingMatches(keyEvent('p', { altKey: true, shiftKey: true }), 'alt+shift+p')).toBe(true);
  });

  it('treats meta like ctrl (macOS guests)', () => {
    expect(bindingMatches(keyEvent('k', { metaKey: true }), 'ctrl+k')).toBe(true);
  });

  it('records bindings from events', () => {
    expect(bindingFromEvent(keyEvent('T', { shiftKey: true }))).toBe('t');
    expect(bindingFromEvent(keyEvent('ArrowLeft'))).toBe('ArrowLeft');
    expect(bindingFromEvent(keyEvent('b', { ctrlKey: true }))).toBe('ctrl+b');
    expect(bindingFromEvent(keyEvent('Control'))).toBeNull();
  });

  it('formats bindings for display', () => {
    expect(formatBinding('ctrl+b')).toBe('Ctrl + B');
    expect(formatBinding('ArrowRight')).toBe('ARROWRIGHT');
  });

  it('detects shortcut collisions with conflict detection', () => {
    const shortcuts = {
      prevChapter: 'ArrowLeft',
      nextChapter: 'ArrowRight',
      closeReader: 'Escape',
      ttsPlayPause: 't',
      bookmark: 'b',
    } as any;

    // Trying to assign 't' to bookmark should conflict with ttsPlayPause
    const conflict = findShortcutConflict(shortcuts, 'bookmark', 't');
    expect(conflict).toBe('ttsPlayPause');

    // Free key should return null
    const free = findShortcutConflict(shortcuts, 'bookmark', 'z');
    expect(free).toBeNull();

    // Re-assigning same key to itself is not a conflict
    expect(findShortcutConflict(shortcuts, 'ttsPlayPause', 't')).toBeNull();
  });
});

describe('bionic reading', () => {
  it('bolds fixation points based on word length', () => {
    expect(bionicWord('a')).toBe('<b>a</b>');
    expect(bionicWord('the')).toBe('<b>t</b>he');
    expect(bionicWord('read')).toBe('<b>re</b>ad');
    expect(bionicWord('chapter')).toBe('<b>cha</b>pter');
    expect(bionicWord('extraordinary')).toBe('<b>extrao</b>rdinary');
  });

  it('formats full text into bionic html while preserving punctuation', () => {
    const result = formatBionicHtml('Read faster, understand better.');
    expect(result).toContain('<b>Re</b>ad');
    expect(result).toContain('<b>fa</b>ster,');
    expect(result).toContain('<b>be</b>tter.');
  });
});

describe('contrast & WCAG AA evaluation', () => {
  it('correctly passes high contrast colors for WCAG AA', () => {
    const blackOnWhite = evaluateContrast('#000000', '#ffffff');
    expect(blackOnWhite.ratio).toBeGreaterThan(15);
    expect(blackOnWhite.passAA).toBe(true);
    expect(blackOnWhite.passAAA).toBe(true);

    const darkOnSepia = evaluateContrast('#2b2418', '#f7f1e8');
    expect(darkOnSepia.passAA).toBe(true);
    expect(darkOnSepia.ratio).toBeGreaterThan(9);
  });

  it('correctly detects low contrast and flags WCAG AA failure', () => {
    // Light gray on white
    const lowContrast = evaluateContrast('#bbbbbb', '#ffffff');
    expect(lowContrast.passAA).toBe(false);
    expect(lowContrast.ratio).toBeLessThan(4.5);
  });
});

describe('reader paper themes (independent of the app theme)', () => {
  it('reports the real per-theme ratio instead of a false 1:1 failure', () => {
    for (const theme of ['light', 'dark', 'sepia'] as const) {
      // Previously the badge passed `var(--text-primary)` strings, which
      // parsed to nothing and made every theme "Fails WCAG AA" at ratio 1.
      const { text, background } = contrastPair(theme, {
        background: '#000000',
        text: '#ffffff',
        accent: '#888888',
      });
      const rating = evaluateContrast(text, background);
      expect(rating.ratio).toBeGreaterThan(4.5);
      expect(rating.passAA).toBe(true);
    }
  });

  it('keeps a distinct paper color per built-in theme', () => {
    const backgrounds = new Set(
      (['light', 'dark', 'sepia'] as const).map((theme) => PANE_THEME_COLORS[theme].background),
    );
    expect(backgrounds.size).toBe(3);
  });

  it('uses the user colors for the custom theme', () => {
    const custom = { background: '#ffffff', text: '#111111', accent: '#333333' };
    expect(contrastPair('custom', custom)).toEqual({ text: '#111111', background: '#ffffff' });
  });
});

describe('per-novel settings overrides', () => {
  it('saves and loads overrides for specific novel', () => {
    const novelId = 42;
    saveNovelOverrides(novelId, { fontSize: 24, fontFamily: 'atkinson' });
    const loaded = loadNovelOverrides(novelId);
    expect(loaded?.fontSize).toBe(24);
    expect(loaded?.fontFamily).toBe('atkinson');

    saveNovelOverrides(novelId, null);
    expect(loadNovelOverrides(novelId)).toBeNull();
  });
});

describe('markdown utilities & export', () => {
  it('renders markdown notes to safe HTML elements', () => {
    const md = '# Header\n**Bold note** and *italic* and `code`.\n- Bullet 1\n- Bullet 2\n> A quote';
    const html = renderNoteMarkdown(md);
    expect(html).toContain('<h2>Header</h2>');
    expect(html).toContain('<strong>Bold note</strong>');
    expect(html).toContain('<em>italic</em>');
    expect(html).toContain('<code>code</code>');
    expect(html).toContain('<ul><li>Bullet 1</li><li>Bullet 2</li></ul>');
    expect(html).toContain('<blockquote>A quote</blockquote>');
  });

  it('exports highlights and notes to structured markdown document', () => {
    const novel = { id: 1, title: 'Lord of the Mysteries', author: 'Cuttlefish' };
    const chapters = [{ chapter_index: 1, title: 'Crimson' } as Chapter];
    const annotations: ReaderAnnotation[] = [
      {
        id: 101,
        novel_id: 1,
        chapter_index: 1,
        kind: 'highlight',
        mode: 'summary',
        color: 'yellow',
        excerpt: 'Pain! How it hurts!',
        note: '#clue Check the mirror',
        position: 0.1,
        start_offset: 10,
        end_offset: 30,
        created_at: '2026-11-27T00:00:00Z',
        updated_at: '2026-11-27T00:00:00Z',
      },
    ];

    const md = exportAnnotationsToMarkdown(novel, chapters, annotations);
    expect(md).toContain('# Highlights & Annotations: Lord of the Mysteries');
    expect(md).toContain('*Author: Cuttlefish*');
    expect(md).toContain('## Crimson (#1)');
    expect(md).toContain('> Pain! How it hurts!');
    expect(md).toContain('**Note:**\n#clue Check the mirror');
  });
});

describe('reading stats and streaks', () => {
  it('records reading time and calculates streaks', () => {
    window.localStorage.removeItem(READING_STATS_KEY);

    // Record 120 seconds of reading
    const s1 = recordReadingSeconds(120);
    expect(s1.totalSeconds).toBe(120);

    // Record chapter completion
    const s2 = recordChapterCompleted(1, 5);
    expect(s2.totalSeconds).toBe(120);

    // Test streak calculation with deterministic system time
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date('2026-11-27T12:00:00Z'));
      const history = {
        '2026-11-25': { date: '2026-11-25', seconds: 600, chapters: [1] },
        '2026-11-26': { date: '2026-11-26', seconds: 800, chapters: [2] },
        '2026-11-27': { date: '2026-11-27', seconds: 900, chapters: [3] },
      };
      const streaks = calculateStreaks(history);
      expect(streaks.longestStreak).toBe(3);

      const pastData = getPastDaysData(history, 7);
      expect(pastData.length).toBe(7);
      expect(pastData[pastData.length - 1].minutes).toBe(15); // 900s / 60
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('chapter picker filtering', () => {
  const chapters = [
    { chapter_index: 1, title: 'The Beginning' },
    { chapter_index: 12, title: 'Battle at Dawn' },
    { chapter_index: 21, title: 'The Beginning of the End' },
  ] as unknown as Chapter[];

  it('returns everything unfiltered, best matches first otherwise', () => {
    expect(filterChapters(chapters, '', 1).length).toBe(3);
    const byIndex = filterChapters(chapters, '12', 1);
    expect(byIndex[0].chapter_index).toBe(12);
    const byTitle = filterChapters(chapters, 'beginning', 21);
    expect(byTitle[0].chapter_index).toBe(21);
  });

  it('finds nothing for garbage queries', () => {
    expect(filterChapters(chapters, 'zzz-not-here', 1)).toEqual([]);
  });
});
