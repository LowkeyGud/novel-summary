/**
 * exportFormats — the shape of the `export.format_options` setting.
 *
 * Mirrors `sidecar/exporter/options.py` (the strict validation boundary).
 * The UI works on a full, defaulted object; saving sends the complete JSON
 * so the sidecar's per-block validation always sees every block. A stored
 * value missing keys (or corrupt) is merged over the defaults field-by-
 * field, so a hand-edited row can never crash the settings form.
 */

export type FormatKind = 'epub' | 'pdf' | 'txt' | 'markdown' | 'html';

/** The draggable document sections (EPUB + PDF). */
export const DOCUMENT_SECTIONS = ['cover', 'toc', 'chapters'] as const;
export type DocumentSection = (typeof DOCUMENT_SECTIONS)[number];

export const SECTION_LABELS: Record<DocumentSection, string> = {
  cover: 'Cover page',
  toc: 'Table of contents',
  chapters: 'Chapters',
};

export interface SharedFormatOptions {
  sections: DocumentSection[];
  include_cover: boolean;
  include_toc: boolean;
  chapter_heading_template: string;
  include_chapter_numbers: boolean;
  paragraph_style: 'spaced' | 'indent';
  font_family: 'serif' | 'sans';
  font_size_pt: number;
  drop_cap: boolean;
}

export interface EpubFormatOptions extends SharedFormatOptions {
  include_nav_page: boolean;
}

export interface PdfFormatOptions extends SharedFormatOptions {
  page_size: 'A4' | 'Letter';
  page_margins_cm: number;
  include_page_numbers: boolean;
  include_running_header: boolean;
}

export interface TxtFormatOptions {
  include_title_header: boolean;
  chapter_heading_template: string;
  include_chapter_numbers: boolean;
  separator: string;
}

export interface MarkdownFormatOptions {
  include_title_header: boolean;
  include_toc: boolean;
  chapter_heading_template: string;
  include_chapter_numbers: boolean;
  separator: string;
}

export interface HtmlFormatOptions {
  sections: DocumentSection[];
  include_cover: boolean;
  include_toc: boolean;
  chapter_heading_template: string;
  include_chapter_numbers: boolean;
  paragraph_style: 'spaced' | 'indent';
  font_family: 'serif' | 'sans';
  font_size_pt: number;
  drop_cap: boolean;
  one_chapter_per_page: boolean;
}

export interface ExportFormatOptions {
  epub: EpubFormatOptions;
  pdf: PdfFormatOptions;
  txt: TxtFormatOptions;
  markdown: MarkdownFormatOptions;
  html: HtmlFormatOptions;
}

export const DEFAULT_FORMAT_OPTIONS: ExportFormatOptions = {
  epub: {
    sections: ['cover', 'toc', 'chapters'],
    include_cover: true,
    include_toc: true,
    include_nav_page: true,
    chapter_heading_template: 'Chapter {index}: {title}',
    include_chapter_numbers: true,
    paragraph_style: 'spaced',
    font_family: 'serif',
    font_size_pt: 11,
    drop_cap: false,
  },
  pdf: {
    sections: ['cover', 'toc', 'chapters'],
    include_cover: true,
    include_toc: true,
    chapter_heading_template: 'Chapter {index}: {title}',
    include_chapter_numbers: true,
    paragraph_style: 'spaced',
    font_family: 'serif',
    font_size_pt: 11,
    drop_cap: false,
    page_size: 'A4',
    page_margins_cm: 2,
    include_page_numbers: true,
    include_running_header: true,
  },
  txt: {
    include_title_header: true,
    chapter_heading_template: 'Chapter {index}: {title}',
    include_chapter_numbers: true,
    separator: '--------------------',
  },
  markdown: {
    include_title_header: true,
    include_toc: true,
    chapter_heading_template: 'Chapter {index}: {title}',
    include_chapter_numbers: true,
    separator: '---',
  },
  html: {
    sections: ['cover', 'toc', 'chapters'],
    include_cover: true,
    include_toc: true,
    chapter_heading_template: 'Chapter {index}: {title}',
    include_chapter_numbers: true,
    paragraph_style: 'spaced',
    font_family: 'serif',
    font_size_pt: 11,
    drop_cap: false,
    one_chapter_per_page: true,
  },
};

/** Parse a stored `export.format_options` value (lenient merge; never throws). */
export function parseFormatOptions(raw: string | undefined): ExportFormatOptions {
  if (raw === undefined) return structuredClone(DEFAULT_FORMAT_OPTIONS);
  let decoded: unknown;
  try {
    decoded = JSON.parse(raw);
  } catch {
    return structuredClone(DEFAULT_FORMAT_OPTIONS);
  }
  if (decoded === null || typeof decoded !== 'object' || Array.isArray(decoded)) {
    return structuredClone(DEFAULT_FORMAT_OPTIONS);
  }
  const source = decoded as Record<string, unknown>;
  const merged = structuredClone(DEFAULT_FORMAT_OPTIONS);
  for (const kind of ['epub', 'pdf', 'txt', 'markdown', 'html'] as const) {
    const block = source[kind];
    if (block === null || typeof block !== 'object' || Array.isArray(block)) continue;
    const target = merged[kind] as unknown as Record<string, unknown>;
    for (const [key, value] of Object.entries(block as Record<string, unknown>)) {
      if (key in target && value !== null && typeof value === typeof target[key]) {
        (target as Record<string, unknown>)[key] = value;
      }
    }
    // Extra guard for the sections list: must be a permutation of the
    // known tokens (the sidecar 422s on anything else; we sanitize here).
    const sections = (target as { sections?: unknown }).sections;
    if (
      !Array.isArray(sections) ||
      sections.length !== DOCUMENT_SECTIONS.length ||
      !DOCUMENT_SECTIONS.every((s) => sections.includes(s))
    ) {
      (target as { sections: DocumentSection[] }).sections = [...DOCUMENT_SECTIONS];
    }
  }
  return merged;
}

/** Reorder a sections list by moving one item onto another's index. */
export function reorderSections(
  sections: DocumentSection[],
  fromIndex: number,
  toIndex: number,
): DocumentSection[] {
  const next = [...sections];
  const [moved] = next.splice(fromIndex, 1);
  next.splice(toIndex, 0, moved);
  return next;
}
