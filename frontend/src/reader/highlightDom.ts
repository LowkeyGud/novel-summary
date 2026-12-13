/**
 * highlightDom — anchoring character offsets into rendered pane DOM.
 *
 * The sidecar stores highlights/notes as character offsets into the pane's
 * PLAIN text (the rendered container's textContent — immutable once a
 * chapter is scraped/summarized). This module maps those offsets back onto
 * live DOM text nodes:
 *
 * - `selectionOffsets` — the current text selection as absolute offsets
 *   (the create-highlight / note / define / listen flows),
 * - `applyInlineMarks` — re-render saved highlights + the TTS sentence by
 *   walking text nodes and wrapping the ranges in <mark>/<span> elements
 *   (the container's innerHTML is restored from a pristine snapshot first,
 *   so re-applying is always idempotent),
 * - `rangeRect` — locate an offset range to scroll it into view.
 *
 * Everything is defensive: a highlight whose excerpt no longer matches (a
 * re-saved summary changing the text) skips silently instead of corrupting
 * the pane.
 */

export interface OffsetRange {
  start: number;
  end: number;
}

export interface InlineHighlight extends OffsetRange {
  color: string; // highlight color key (yellow/green/blue/pink/purple)
  id: number;
  kind: 'highlight' | 'note';
}

interface TextNodeSlice {
  node: Text;
  start: number; // absolute offset of the slice start
  end: number; // absolute offset of the slice end
}

/** Concatenated plain text of the container (the anchor space). */
export function containerText(container: HTMLElement): string {
  return container.textContent ?? '';
}

export interface TextChunk {
  /** Absolute offset of the chunk start inside container.textContent. */
  start: number;
  /** Chunk text — ends at a hard break (block element or <br>). */
  text: string;
}

const BLOCK_TAGS = new Set([
  'P',
  'H1',
  'H2',
  'H3',
  'H4',
  'H5',
  'H6',
  'BLOCKQUOTE',
  'LI',
  'DIV',
  'UL',
  'OL',
  'PRE',
  'TABLE',
  'TR',
  'TD',
  'TH',
  'HR',
]);

/**
 * Contiguous runs of text separated by hard breaks — block elements and
 * <br>. Rendered pane HTML jams paragraph text together in textContent
 * (block tags and <br> contribute no characters), so plain textContent is
 * unusable for sentence segmentation. Chunks restore the structure WITHOUT
 * changing the anchor space: concatenated chunks are byte-identical to
 * container.textContent, keeping selection offsets, highlights and inline
 * marks valid.
 */
export function collectTextChunks(root: HTMLElement): TextChunk[] {
  const chunks: TextChunk[] = [];
  let cursor = 0;
  let current: TextChunk | null = null;

  const flush = () => {
    if (current !== null && current.text.length > 0) {
      chunks.push(current);
    }
    current = null;
  };

  const visit = (node: Node): void => {
    if (node.nodeType === Node.TEXT_NODE) {
      const data = (node as Text).data;
      if (data.length === 0) return;
      if (current === null) current = { start: cursor, text: '' };
      current.text += data;
      cursor += data.length;
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const el = node as Element;
    if (el.tagName === 'BR') {
      flush();
      return;
    }
    const isBlock = BLOCK_TAGS.has(el.tagName);
    if (isBlock) flush();
    const children = el.childNodes;
    for (let i = 0; i < children.length; i += 1) {
      visit(children[i]);
    }
    if (isBlock) flush();
  };

  const top = root.childNodes;
  for (let i = 0; i < top.length; i += 1) {
    visit(top[i]);
  }
  flush();
  return chunks;
}

/**
 * Absolute [start, end) offsets of the current selection inside `container`.
 * Returns null when the selection is empty or outside the container.
 */
export function selectionOffsets(container: HTMLElement): OffsetRange | null {
  const selection = window.getSelection();
  if (selection === null || selection.rangeCount === 0 || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!container.contains(range.commonAncestorContainer)) return null;

  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  let offset = 0;
  let start: number | null = null;
  let end: number | null = null;
  let node: Node | null;
  while ((node = walker.nextNode()) !== null) {
    const textNode = node as Text;
    const len = textNode.data.length;
    if (node === range.startContainer) {
      start = offset + range.startOffset;
    }
    if (node === range.endContainer) {
      end = offset + range.endOffset;
    }
    offset += len;
  }
  if (start === null || end === null) return null;
  if (end <= start) return null;
  return { start, end };
}

/**
 * First text node + offset at an absolute position (for scrolling to an
 * anchor). Null when the offset is beyond the content.
 */
function locateOffset(container: HTMLElement, target: number): { node: Text; offset: number } | null {
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  let offset = 0;
  let node: Node | null;
  while ((node = walker.nextNode()) !== null) {
    const textNode = node as Text;
    if (target <= offset + textNode.data.length) {
      return { node: textNode, offset: target - offset };
    }
    offset += textNode.data.length;
  }
  return null;
}

/** Client rect spanning an offset range (for scroll-into-view). */
export function rangeRect(container: HTMLElement, range: OffsetRange): DOMRect | null {
  const from = locateOffset(container, range.start);
  const to = locateOffset(container, range.end);
  if (from === null || to === null) return null;
  try {
    const domRange = document.createRange();
    domRange.setStart(from.node, from.offset);
    domRange.setEnd(to.node, to.offset);
    return domRange.getBoundingClientRect();
  } catch {
    return null;
  }
}

/**
 * Collect the per-text-node slices a range covers. A highlight stored as
 * one offset range typically spans several text nodes (one per paragraph /
 * inline tag) — each becomes its own wrapped slice.
 */
function slicesForRange(container: HTMLElement, range: OffsetRange): TextNodeSlice[] {
  const slices: TextNodeSlice[] = [];
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  let offset = 0;
  let node: Node | null;
  while ((node = walker.nextNode()) !== null) {
    const textNode = node as Text;
    const nodeStart = offset;
    const nodeEnd = offset + textNode.data.length;
    offset = nodeEnd;
    if (nodeEnd <= range.start) continue;
    if (nodeStart >= range.end) break;
    const sliceStart = Math.max(range.start, nodeStart) - nodeStart;
    const sliceEnd = Math.min(range.end, nodeEnd) - nodeStart;
    if (sliceEnd > sliceStart) {
      slices.push({ node: textNode, start: sliceStart, end: sliceEnd });
    }
  }
  return slices;
}

/**
 * Re-render inline marks on a pane container.
 *
 * `baseHtml` is the pristine (sanitized) HTML the pane rendered — marks are
 * always applied onto a fresh copy, so calling this after every state change
 * is safe and idempotent. `highlights` are the saved annotations;
 * `ttsRange` is the sentence currently being read (span.tts-sentence).
 */
export function applyInlineMarks(
  container: HTMLElement,
  baseHtml: string,
  highlights: InlineHighlight[],
  ttsRange: OffsetRange | null,
): void {
  container.innerHTML = baseHtml;

  const apply = (range: OffsetRange, cssClass: string, annotationId: number | null) => {
    if (range.end <= range.start) return;
    const slices = slicesForRange(container, range);
    for (const slice of slices) {
      try {
        const wrap = document.createElement('mark');
        wrap.className = cssClass;
        if (annotationId !== null) wrap.dataset.annotationId = String(annotationId);
        const domRange = document.createRange();
        domRange.setStart(slice.node, slice.start);
        domRange.setEnd(slice.node, slice.end);
        domRange.surroundContents(wrap);
      } catch {
        // Cross-node or split failures leave that slice unwrapped — cosmetic.
      }
    }
  };

  for (const highlight of highlights) {
    apply(
      highlight,
      `hl hl--${highlight.color}${highlight.kind === 'note' ? ' hl--note' : ''}`,
      highlight.id,
    );
  }
  if (ttsRange !== null) {
    apply(ttsRange, 'tts-sentence', null);
  }
}

/** Restore the pristine HTML (removing all marks). */
export function restoreBaseHtml(container: HTMLElement, baseHtml: string): void {
  container.innerHTML = baseHtml;
}

/** Find a stored highlight whose anchor starts exactly at `offset`. */
export function highlightAtOffset(
  highlights: InlineHighlight[],
  offset: number,
): InlineHighlight | null {
  return (
    highlights.find((h) => offset >= h.start && offset < h.end) ?? null
  );
}
