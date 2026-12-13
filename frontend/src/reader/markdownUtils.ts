/**
 * markdownUtils — Markdown parsing for reader notes and export of annotations.
 */

import type { Chapter, NovelWithProgress, ReaderAnnotation } from '../../../contracts/entities';

/**
 * Escapes raw text for safe display.
 */
function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/**
 * Simple, safe markdown parser for reader notes (renders inline formatting,
 * lists, quotes and code blocks without raw dangerous HTML).
 */
export function renderNoteMarkdown(raw: string): string {
  if (!raw.trim()) return '';

  const lines = raw.split(/\r?\n/);
  const out: string[] = [];
  let inList = false;

  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
      if (!inList) {
        out.push('<ul>');
        inList = true;
      }
      const itemContent = formatInlineMarkdown(escapeHtml(trimmed.slice(2).trim()));
      out.push(`<li>${itemContent}</li>`);
      continue;
    }

    if (inList) {
      out.push('</ul>');
      inList = false;
    }

    if (trimmed.startsWith('> ')) {
      const quoteContent = formatInlineMarkdown(escapeHtml(trimmed.slice(2).trim()));
      out.push(`<blockquote>${quoteContent}</blockquote>`);
      continue;
    }

    if (trimmed.startsWith('### ')) {
      out.push(`<h4>${formatInlineMarkdown(escapeHtml(trimmed.slice(4)))}</h4>`);
      continue;
    }
    if (trimmed.startsWith('## ')) {
      out.push(`<h3>${formatInlineMarkdown(escapeHtml(trimmed.slice(3)))}</h3>`);
      continue;
    }
    if (trimmed.startsWith('# ')) {
      out.push(`<h2>${formatInlineMarkdown(escapeHtml(trimmed.slice(2)))}</h2>`);
      continue;
    }

    if (trimmed.length === 0) {
      continue;
    }

    out.push(`<p>${formatInlineMarkdown(escapeHtml(trimmed))}</p>`);
  }

  if (inList) {
    out.push('</ul>');
  }

  return out.join('');
}

function formatInlineMarkdown(text: string): string {
  return text
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/__(.+?)__/g, '<strong>$1</strong>')
    .replace(/\*(.+?)\*/g, '<em>$1</em>')
    .replace(/_(.+?)_/g, '<em>$1</em>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

/**
 * Formats a novel's highlights and notes into a clean, complete Markdown document.
 */
export function exportAnnotationsToMarkdown(
  novel: NovelWithProgress | { id: number; title: string; author?: string | null },
  chapters: Chapter[],
  annotations: ReaderAnnotation[],
): string {
  const chapterMap = new Map<number, string>();
  for (const ch of chapters) {
    chapterMap.set(ch.chapter_index, ch.title ?? `Chapter ${ch.chapter_index}`);
  }

  const lines: string[] = [];
  lines.push(`# Highlights & Annotations: ${novel.title}`);
  if (novel.author) {
    lines.push(`*Author: ${novel.author}*`);
  }
  lines.push(`*Exported on ${new Date().toLocaleDateString()} from NovelSummary*\n`);

  // Group by chapter
  const byChapter = new Map<number, ReaderAnnotation[]>();
  for (const ann of annotations) {
    const list = byChapter.get(ann.chapter_index) ?? [];
    list.push(ann);
    byChapter.set(ann.chapter_index, list);
  }

  const sortedChapterIndexes = [...byChapter.keys()].sort((a, b) => a - b);

  if (sortedChapterIndexes.length === 0) {
    lines.push('*(No highlights or annotations recorded)*');
    return lines.join('\n');
  }

  for (const chIndex of sortedChapterIndexes) {
    const chTitle = chapterMap.get(chIndex) ?? `Chapter ${chIndex}`;
    lines.push(`## ${chTitle} (#${chIndex})\n`);

    const items = byChapter.get(chIndex)!;
    items.sort((a, b) => (a.start_offset ?? -1) - (b.start_offset ?? -1));

    for (const ann of items) {
      const kindLabel = ann.kind === 'bookmark' ? '🔖 Bookmark' : ann.kind === 'note' ? '📝 Note' : '🖍️ Highlight';
      const colorLabel = ann.color ? ` [${ann.color}]` : '';
      const modeLabel = ` (${ann.mode})`;

      lines.push(`### ${kindLabel}${colorLabel}${modeLabel}`);

      if (ann.excerpt) {
        lines.push(`> ${ann.excerpt}\n`);
      }

      if (ann.note) {
        lines.push(`**Note:**\n${ann.note}\n`);
      }

      lines.push(`*Saved at: ${new Date(ann.created_at).toLocaleString()}*\n`);
    }

    lines.push('---\n');
  }

  return lines.join('\n');
}

/**
 * Triggers a browser file download of text content as a Markdown file.
 */
export function downloadMarkdownFile(filename: string, content: string): void {
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
