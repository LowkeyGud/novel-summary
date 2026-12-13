import { useState } from 'react';
import {
  DEFAULT_FORMAT_OPTIONS,
  SECTION_LABELS,
  reorderSections,
  type DocumentSection,
  type EpubFormatOptions,
  type ExportFormatOptions,
  type PdfFormatOptions,
  type SharedFormatOptions,
  type TxtFormatOptions,
} from '../lib/exportFormats';
import { cx } from '../lib/cx';
import { Button } from './Button';
import { Checkbox } from './Checkbox';
import { GripVerticalIcon } from './icons';

export interface ExportFormatEditorProps {
  options: ExportFormatOptions;
  onChange: (next: ExportFormatOptions) => void;
  disabled?: boolean;
}

type Tab = 'epub' | 'pdf' | 'txt';

const TABS: Array<{ key: Tab; label: string; hint: string }> = [
  { key: 'epub', label: 'EPUB', hint: 'Ebook readers — sections, typography, nav page' },
  { key: 'pdf', label: 'PDF', hint: 'Print layout — sections, typography, page setup' },
  { key: 'txt', label: 'TXT', hint: 'Plain text — header, headings, separator' },
];

/**
 * Power-user export format editor (item 10): one tab per format, each with
 * a drag-to-reorder document-sections list (EPUB/PDF), include toggles and
 * typography/page-setup fields. Changes flow up through `onChange` and are
 * persisted by the Settings "Save settings" button as one settings row.
 */
export function ExportFormatEditor({ options, onChange, disabled }: ExportFormatEditorProps) {
  const [tab, setTab] = useState<Tab>('epub');
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);

  function patchEpub(values: Partial<EpubFormatOptions>) {
    onChange({ ...options, epub: { ...options.epub, ...values } });
  }

  function patchPdf(values: Partial<PdfFormatOptions>) {
    onChange({ ...options, pdf: { ...options.pdf, ...values } });
  }

  function patchTxt(values: Partial<TxtFormatOptions>) {
    onChange({ ...options, txt: { ...options.txt, ...values } });
  }

  /** Fields shared by EPUB + PDF (sections, typography). */
  function patchShared(values: Partial<SharedFormatOptions>) {
    if (tab === 'epub') patchEpub(values);
    else if (tab === 'pdf') patchPdf(values);
  }

  /** Fields that exist on every format (the heading template). */
  function patchSharedOrTxt(
    values: Partial<Pick<SharedFormatOptions, 'chapter_heading_template'>> &
      Partial<Pick<TxtFormatOptions, 'chapter_heading_template'>>,
  ) {
    if (tab === 'txt') patchTxt(values);
    else patchShared(values);
  }

  function moveSection(from: number, to: number) {
    if (from === to) return;
    const current = tab === 'epub' ? options.epub.sections : options.pdf.sections;
    const next = reorderSections(current, from, to);
    patchShared({ sections: next });
  }

  const current = options[tab];
  /** The EPUB/PDF block when the current tab has shared document sections. */
  const shared: EpubFormatOptions | PdfFormatOptions | null =
    tab === 'txt' ? null : tab === 'epub' ? options.epub : options.pdf;

  return (
    <div className="fmt-editor">
      <div className="fmt-editor__tabs" role="tablist" aria-label="Export formats">
        {TABS.map((entry) => (
          <button
            key={entry.key}
            type="button"
            role="tab"
            aria-selected={tab === entry.key}
            className={cx('fmt-editor__tab', tab === entry.key && 'fmt-editor__tab--active')}
            onClick={() => setTab(entry.key)}
          >
            {entry.label}
          </button>
        ))}
      </div>
      <p className="field__hint">{TABS.find((entry) => entry.key === tab)?.hint}</p>

      {/* Document sections — drag to reorder (EPUB + PDF). */}
      {shared !== null && (
        <div className="fmt-editor__block">
          <span className="fmt-editor__label">Document sections</span>
          <span className="field__hint">
            Drag to choose the order; untick to leave a section out.
          </span>
          <ul className="fmt-editor__sections">
            {shared.sections.map((section: DocumentSection, index: number) => {
              const included =
                section === 'cover'
                  ? shared.include_cover
                  : section === 'toc'
                    ? shared.include_toc
                    : true; // chapters always present
              return (
                <li
                  key={section}
                  className={cx(
                    'fmt-editor__section',
                    dragOverIndex === index && 'fmt-editor__section--over',
                    dragIndex === index && 'fmt-editor__section--dragging',
                    !included && 'fmt-editor__section--off',
                  )}
                  draggable={!disabled}
                  onDragStart={(e) => {
                    setDragIndex(index);
                    e.dataTransfer.effectAllowed = 'move';
                  }}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragOverIndex(index);
                  }}
                  onDragLeave={() => setDragOverIndex((over) => (over === index ? null : over))}
                  onDrop={(e) => {
                    e.preventDefault();
                    if (dragIndex !== null) moveSection(dragIndex, index);
                    setDragIndex(null);
                    setDragOverIndex(null);
                  }}
                  onDragEnd={() => {
                    setDragIndex(null);
                    setDragOverIndex(null);
                  }}
                >
                  <span className="fmt-editor__grip" aria-hidden>
                    <GripVerticalIcon size={14} />
                  </span>
                  <span className="fmt-editor__section-name">{SECTION_LABELS[section]}</span>
                  {section !== 'chapters' && (
                    <Checkbox
                      label="Include"
                      checked={included}
                      disabled={disabled}
                      onCheckedChange={(checked) => {
                        if (section === 'cover') patchShared({ include_cover: checked });
                        else patchShared({ include_toc: checked });
                      }}
                    />
                  )}
                  <span className="fmt-editor__section-order">{index + 1}</span>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {/* Chapters & typography (all formats). */}
      <div className="fmt-editor__block">
        <span className="fmt-editor__label">Chapters &amp; typography</span>
        {shared !== null && (
          <div className="fmt-editor__grid">
            <Checkbox
              label="Number chapters"
              checked={shared.include_chapter_numbers}
              disabled={disabled}
              onCheckedChange={(checked) => patchShared({ include_chapter_numbers: checked })}
              description="Uncheck to export bare titles."
            />
            <Checkbox
              label="Drop cap first letter"
              checked={shared.drop_cap}
              disabled={disabled}
              onCheckedChange={(checked) => patchShared({ drop_cap: checked })}
              description="Off by default — the large first letter was removed from the default format."
            />
          </div>
        )}
        <div className="field">
          <label className="field__label" htmlFor={`fmt-template-${tab}`}>
            Chapter heading template
          </label>
          <input
            id={`fmt-template-${tab}`}
            type="text"
            className="field__input"
            value={current.chapter_heading_template}
            disabled={disabled}
            spellCheck={false}
            onChange={(e) => patchSharedOrTxt({ chapter_heading_template: e.target.value })}
          />
          <span className="field__hint">
            Placeholders: {'{index}'} and {'{title}'}. With "Number chapters" off, {'{index}'} is
            dropped.
          </span>
        </div>
        {shared !== null && (
          <div className="fmt-editor__grid fmt-editor__grid--three">
            <div className="field">
              <label className="field__label" htmlFor={`fmt-font-${tab}`}>
                Body font
              </label>
              <select
                id={`fmt-font-${tab}`}
                className="field__input"
                value={shared.font_family}
                disabled={disabled}
                onChange={(e) => patchShared({ font_family: e.target.value as 'serif' | 'sans' })}
              >
                <option value="serif">Serif</option>
                <option value="sans">Sans</option>
              </select>
            </div>
            <div className="field">
              <label className="field__label" htmlFor={`fmt-size-${tab}`}>
                Body size (pt)
              </label>
              <input
                id={`fmt-size-${tab}`}
                type="number"
                min={6}
                max={28}
                className="field__input"
                value={shared.font_size_pt}
                disabled={disabled}
                onChange={(e) => patchShared({ font_size_pt: Number(e.target.value) || 11 })}
              />
            </div>
            <div className="field">
              <label className="field__label" htmlFor={`fmt-par-${tab}`}>
                Paragraphs
              </label>
              <select
                id={`fmt-par-${tab}`}
                className="field__input"
                value={shared.paragraph_style}
                disabled={disabled}
                onChange={(e) =>
                  patchShared({ paragraph_style: e.target.value as 'spaced' | 'indent' })
                }
              >
                <option value="spaced">Spaced (blank line)</option>
                <option value="indent">Book style (first-line indent)</option>
              </select>
            </div>
          </div>
        )}
      </div>

      {/* Format-specific extras. */}
      {tab === 'epub' && (
        <div className="fmt-editor__block">
          <span className="fmt-editor__label">EPUB extras</span>
          <Checkbox
            label="Show the reader nav page"
            checked={options.epub.include_nav_page}
            disabled={disabled}
            onCheckedChange={(checked) => patchEpub({ include_nav_page: checked })}
            description="The generated nav document in the book spine (the spec-required nav file always exists)."
          />
        </div>
      )}
      {tab === 'pdf' && (
        <div className="fmt-editor__block">
          <span className="fmt-editor__label">Page setup</span>
          <div className="fmt-editor__grid fmt-editor__grid--three">
            <div className="field">
              <label className="field__label" htmlFor="fmt-page-size">
                Page size
              </label>
              <select
                id="fmt-page-size"
                className="field__input"
                value={options.pdf.page_size}
                disabled={disabled}
                onChange={(e) => patchPdf({ page_size: e.target.value as 'A4' | 'Letter' })}
              >
                <option value="A4">A4</option>
                <option value="Letter">Letter</option>
              </select>
            </div>
            <div className="field">
              <label className="field__label" htmlFor="fmt-margins">
                Margins (cm)
              </label>
              <input
                id="fmt-margins"
                type="number"
                min={0.5}
                max={5}
                step={0.5}
                className="field__input"
                value={options.pdf.page_margins_cm}
                disabled={disabled}
                onChange={(e) => patchPdf({ page_margins_cm: Number(e.target.value) || 2 })}
              />
            </div>
          </div>
          <div className="fmt-editor__grid">
            <Checkbox
              label="Page numbers"
              checked={options.pdf.include_page_numbers}
              disabled={disabled}
              onCheckedChange={(checked) => patchPdf({ include_page_numbers: checked })}
            />
            <Checkbox
              label="Running header (book title)"
              checked={options.pdf.include_running_header}
              disabled={disabled}
              onCheckedChange={(checked) => patchPdf({ include_running_header: checked })}
            />
          </div>
        </div>
      )}
      {tab === 'txt' && (
        <div className="fmt-editor__block">
          <span className="fmt-editor__label">TXT layout</span>
          <Checkbox
            label="Title header (title + by author)"
            checked={options.txt.include_title_header}
            disabled={disabled}
            onCheckedChange={(checked) => patchTxt({ include_title_header: checked })}
          />
          <div className="field">
            <label className="field__label" htmlFor="fmt-separator">
              Chapter separator
            </label>
            <input
              id="fmt-separator"
              type="text"
              className="field__input"
              value={options.txt.separator}
              disabled={disabled}
              spellCheck={false}
              onChange={(e) => patchTxt({ separator: e.target.value })}
            />
            <span className="field__hint">The line drawn under every chapter heading.</span>
          </div>
        </div>
      )}

      <div className="fmt-editor__reset">
        <Button
          size="sm"
          variant="ghost"
          disabled={disabled}
          onClick={() =>
            onChange({
              ...options,
              [tab]: structuredClone(DEFAULT_FORMAT_OPTIONS[tab]),
            })
          }
        >
          Reset {tab.toUpperCase()} to defaults
        </Button>
      </div>
    </div>
  );
}
