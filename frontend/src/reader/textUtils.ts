/**
 * textUtils — plain-text segmentation helpers shared by the reader features.
 *
 * Sentence segmentation drives TTS (utter one sentence at a time, highlight
 * the one being read) and every absolute character offset in the pane (the
 * highlight anchors stored in the sidecar are offsets into the pane's PLAIN
 * text, which is exactly `container.textContent` of the rendered pane).
 */

import type { TextChunk } from './highlightDom';

export interface SentenceSegment {
  text: string;
  /** Absolute char offset of the sentence start inside the pane text. */
  start: number;
  /** Absolute char offset one past the sentence end. */
  end: number;
}

/** Segments above this length are split at clause marks (edge-tts silently
 * truncates very long text, which used to skip half a chapter's audio). */
const MAX_SEGMENT_CHARS = 600;

const CLAUSE_CHAR = /[,;:，、；：]/;
const CJK_CLAUSE_CHAR = /[，、；：]/;

/** Titles/abbreviations whose trailing dot does not end a sentence
 * (mirrors sidecar/tts/normalize.py). */
const ABBREVIATIONS = new Set([
  'mr',
  'mrs',
  'ms',
  'dr',
  'prof',
  'st',
  'jr',
  'sr',
  'etc',
  'eg',
  'ie',
  'vs',
  'no',
  'cf',
]);

/** True when the word right before the terminator at `i` is a known
 * abbreviation ("Dr. Smith arrived" must not split after "Dr."). */
function precedingAbbreviation(text: string, i: number): boolean {
  let j = i - 1;
  while (
    j >= 0 &&
    (/[A-Za-z]/.test(text[j]) ||
      (text[j] === '.' && j > 0 && /[A-Za-z]/.test(text[j - 1] ?? '')))
  ) {
    j -= 1;
  }
  const token = text.slice(j + 1, i).replace(/\./g, '').toLowerCase();
  return ABBREVIATIONS.has(token);
}

/**
 * Split text into sentence-ish segments on terminator punctuation. The
 * reader never re-synthesizes meaning — this only needs to be good enough
 * for natural listening pauses: a run of chars ending (and next char being
 * whitespace/ EOS) at ".", "!", "?", "…", or an elided ".”" combination.
 * Abbreviations are tolerated: a terminator followed by a lowercase letter
 * with no whitespace (e.g. "Dr.") does not split. CJK terminators (。！？)
 * split without trailing whitespace — CJK prose has none.
 */
export function splitSentences(text: string): SentenceSegment[] {
  const segments: SentenceSegment[] = [];
  const terminator = /[.!?…。！？]/;
  const cjkTerminator = /[。！？]/;
  let start = 0;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (!terminator.test(ch)) continue;
    // Abbreviation dot: never a sentence end regardless of what follows.
    if (precedingAbbreviation(text, i)) continue;
    // Only split when the terminator ENDS a sentence: next is whitespace or
    // EOS (or the terminator is an unambiguous CJK full stop).
    const next = text[i + 1];
    const nextIsBreak = next === undefined || /\s/.test(next);
    // "Dr." / "e.g." — no whitespace, keep going. A quote/paren may sit
    // between the terminator and the break ("He said.‘No’"): look through them.
    let lookahead = i + 1;
    while (lookahead < text.length && /["'”’"')\]」』]/.test(text[lookahead] ?? '')) {
      lookahead += 1;
    }
    const afterQuote = text[lookahead];
    const breakAfterQuote = afterQuote === undefined || /\s/.test(afterQuote);
    if (!(nextIsBreak || breakAfterQuote || cjkTerminator.test(ch))) continue;
    // Include trailing closing quotes/whitespace in the segment.
    let end = i + 1;
    while (end < text.length && /["'”’"')\]」』\s]/.test(text[end] ?? '')) {
      // Stop the greedy swallow at a newline so paragraph breaks survive.
      if (text[end] === '\n' && (end + 1 >= text.length || /\S/.test(text[end + 1] ?? ''))) break;
      end += 1;
    }
    const slice = text.slice(start, end);
    if (slice.trim().length > 0) {
      segments.push({ text: slice, start, end });
    }
    start = end;
  }
  const tail = text.slice(start);
  if (tail.trim().length > 0) {
    segments.push({ text: tail, start, end: text.length });
  }
  return segments;
}

/** Split an over-long segment at clause marks, keeping offsets absolute. */
function splitLongSegment(seg: SentenceSegment, maxChars: number): SentenceSegment[] {
  if (seg.text.length <= maxChars) return [seg];
  // Clause boundaries: after ",;:" + whitespace (Latin prose) or directly
  // after a CJK clause mark (no whitespace follows in CJK text).
  const breaks: number[] = [];
  for (let i = 0; i < seg.text.length; i += 1) {
    const ch = seg.text[i];
    if (!CLAUSE_CHAR.test(ch)) continue;
    if (CJK_CLAUSE_CHAR.test(ch)) {
      breaks.push(i + 1);
      continue;
    }
    let after = i + 1;
    while (after < seg.text.length && /\s/.test(seg.text[after] ?? '')) after += 1;
    breaks.push(after);
  }
  const segments: SentenceSegment[] = [];
  const flush = (from: number, to: number) => {
    const slice = seg.text.slice(from, to);
    if (slice.trim().length > 0) {
      segments.push({ text: slice, start: seg.start + from, end: seg.start + to });
    }
  };
  let pieceStart = 0;
  for (let b = 0; b < breaks.length; b += 1) {
    const nextBreak = b + 1 < breaks.length ? breaks[b + 1] : seg.text.length;
    if (nextBreak - pieceStart >= maxChars) {
      flush(pieceStart, breaks[b]);
      pieceStart = breaks[b];
    }
  }
  flush(pieceStart, seg.text.length);
  return segments.length > 0 ? segments : [seg];
}

/**
 * Sentence segments for a whole pane from its DOM text chunks
 * (`collectTextChunks`). Hard rules, in order:
 * 1. a paragraph / line break (chunk or "\n") always ends a segment — the
 *    owner asked for breaks at full stops OR paragraph changes;
 * 2. sentence terminators split inside a chunk;
 * 3. over-long segments split at clause marks.
 *
 * Offsets are absolute in the pane's textContent anchor space, so highlights,
 * selection offsets and inline marks keep working unchanged.
 */
export function splitSentencesFromChunks(chunks: TextChunk[]): SentenceSegment[] {
  const segments: SentenceSegment[] = [];
  for (const chunk of chunks) {
    let pieceStart = 0;
    const lines = chunk.text.split('\n');
    for (const line of lines) {
      const base = chunk.start + pieceStart;
      for (const seg of splitSentences(line)) {
        if (seg.text.trim().length === 0) continue;
        const absolute: SentenceSegment = {
          text: seg.text,
          start: base + seg.start,
          end: base + seg.end,
        };
        segments.push(...splitLongSegment(absolute, MAX_SEGMENT_CHARS));
      }
      pieceStart += line.length + 1;
    }
  }
  return segments;
}

/** Reading-time estimate text ("≈ 4 min", "≈ 45 s") for a word count. */
export function estimateReadingTime(words: number, wpm: number): string {
  if (words <= 0) return '';
  const seconds = Math.round((words / Math.max(1, wpm)) * 60);
  if (seconds < 60) return `≈ ${seconds}s`;
  const minutes = Math.round(seconds / 60);
  return `≈ ${minutes} min`;
}

export function countWords(text: string): number {
  const trimmed = text.trim();
  if (!trimmed) return 0;
  return trimmed.split(/\s+/).length;
}

/**
 * Normalize text for excerpt matching when re-anchoring highlights: exact
 * offsets win; the normalized comparison tolerates whitespace drift (e.g. a
 * summary re-saved with different line endings).
 */
export function normalizeForMatch(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}
