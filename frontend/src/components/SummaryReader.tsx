import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { useToast } from './Toast';
import { Button } from './Button';
import { cx } from '../lib/cx';
import { ChevronLeftIcon, ChevronRightIcon, CopyIcon, SlidersIcon } from './icons';

export interface SummaryReaderProps {
  novelTitle: string;
  chapterTitle: string;
  chapterIndex: number;
  summaryText: string;
  /** Sanitized rich HTML of the summary (server-side whitelisted) — when
   *  present it replaces the plain-text paragraph rendering so the AI chat's
   *  formatting (headings, lists, bold, tables) is replicated exactly. */
  summaryHtml?: string | null;
  summarizedAt: string | null;
  hasPrev: boolean;
  hasNext: boolean;
  onPrev: () => void;
  onNext: () => void;
}

/** Reader typography settings (Foliate/Readwise-style controls). */
type ReaderFontFamily = 'serif' | 'sans' | 'dyslexic' | 'mono';
type ReaderTheme = 'default' | 'sepia' | 'night';

interface ReaderSettings {
  fontFamily: ReaderFontFamily;
  fontSize: number;      // px, 14–30
  lineHeight: number;    // 1.4–2.2
  maxWidth: number;      // ch-ish px cap, 520–1100
  theme: ReaderTheme;
}

const READER_SETTINGS_KEY = 'ns.reader.settings.v2';

const DEFAULT_SETTINGS: ReaderSettings = {
  fontFamily: 'serif',
  fontSize: 17,
  lineHeight: 1.7,
  maxWidth: 760,
  theme: 'default',
};

const FONT_FAMILY_OPTIONS: Array<{ value: ReaderFontFamily; label: string; css: string }> = [
  { value: 'serif', label: 'Serif', css: 'Georgia, "Iowan Old Style", "Palatino Linotype", serif' },
  { value: 'sans', label: 'Sans', css: 'system-ui, "Segoe UI", -apple-system, sans-serif' },
  { value: 'dyslexic', label: 'Readable', css: '"Verdana", "Tahoma", "Comic Sans MS", sans-serif' },
  { value: 'mono', label: 'Mono', css: '"Cascadia Code", "Consolas", monospace' },
];

const THEME_OPTIONS: Array<{ value: ReaderTheme; label: string }> = [
  { value: 'default', label: 'App' },
  { value: 'sepia', label: 'Sepia' },
  { value: 'night', label: 'Night' },
];

const FONT_SIZE_MIN = 14;
const FONT_SIZE_MAX = 30;
const LINE_HEIGHT_MIN = 1.4;
const LINE_HEIGHT_MAX = 2.2;
const MAX_WIDTH_MIN = 520;
const MAX_WIDTH_MAX = 1100;

/** Defensive load: missing/corrupted storage → defaults, merged per-key. */
function loadReaderSettings(): ReaderSettings {
  try {
    const raw = window.localStorage.getItem(READER_SETTINGS_KEY);
    if (!raw) return DEFAULT_SETTINGS;
    const parsed: unknown = JSON.parse(raw);
    if (parsed === null || typeof parsed !== 'object') return DEFAULT_SETTINGS;
    const merged = { ...DEFAULT_SETTINGS } as Record<string, unknown>;
    const source = parsed as Record<string, unknown>;
    if (FONT_FAMILY_OPTIONS.some((o) => o.value === source.fontFamily)) {
      merged.fontFamily = source.fontFamily;
    }
    if (typeof source.fontSize === 'number') {
      merged.fontSize = Math.min(FONT_SIZE_MAX, Math.max(FONT_SIZE_MIN, source.fontSize));
    }
    if (typeof source.lineHeight === 'number') {
      merged.lineHeight = Math.min(LINE_HEIGHT_MAX, Math.max(LINE_HEIGHT_MIN, source.lineHeight));
    }
    if (typeof source.maxWidth === 'number') {
      merged.maxWidth = Math.min(MAX_WIDTH_MAX, Math.max(MAX_WIDTH_MIN, source.maxWidth));
    }
    if (THEME_OPTIONS.some((o) => o.value === source.theme)) {
      merged.theme = source.theme;
    }
    return merged as unknown as ReaderSettings;
  } catch {
    return DEFAULT_SETTINGS;
  }
}

/**
 * Split summary text into paragraphs on blank lines; single newlines inside a
 * block are preserved as <br />. Rendering is plain text nodes (React escapes)
 * — never dangerouslySetInnerHTML.
 */
function splitParagraphs(text: string): string[] {
  const normalized = text.replace(/\r\n?/g, '\n');
  // Chapters scraped before the paragraph-promotion fix store single-newline
  // paragraphs; when a text has no blank-line breaks, treat every newline as
  // a paragraph boundary (trafilatura emits one line per paragraph).
  const source = /\n\s*\n/.test(normalized)
    ? normalized
    : normalized.replace(/(^|[^\n])\n([^\n]|$)/g, '$1\n\n$2');
  return source
    .split(/\n\s*\n/)
    .map((block) => block.trim())
    .filter((block) => block.length > 0);
}

/** textarea + execCommand fallback for contexts without the async clipboard API. */
function legacyCopy(text: string): void {
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.setAttribute('readonly', '');
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  document.body.appendChild(textarea);
  textarea.select();
  try {
    if (!document.execCommand('copy')) {
      throw new Error('Copy command failed');
    }
  } finally {
    document.body.removeChild(textarea);
  }
}

/** Clipboard with graceful degradation; rejects only when both paths fail. */
async function copyText(text: string): Promise<void> {
  if (navigator.clipboard) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // Permission or context failure — fall through to the legacy path.
    }
  }
  legacyCopy(text);
}

/** Local date formatting (lib/format.ts is owned by another agent — keep local). */
function formatDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

/**
 * Serif summary body rendered as <p> paragraphs with book-like typography.
 * S/M/L text sizes (persisted to localStorage), copy-to-clipboard with a
 * legacy fallback, and prev/next chapter navigation.
 */
export function SummaryReader({
  novelTitle,
  chapterTitle,
  chapterIndex,
  summaryText,
  summaryHtml,
  summarizedAt,
  hasPrev,
  hasNext,
  onPrev,
  onNext,
}: SummaryReaderProps) {
  const { toast } = useToast();
  const [settings, setSettings] = useState<ReaderSettings>(loadReaderSettings);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  // Persist the typography settings whenever any of them changes.
  useEffect(() => {
    try {
      window.localStorage.setItem(READER_SETTINGS_KEY, JSON.stringify(settings));
    } catch {
      // Ignore persistence failures — the reader still works for this session.
    }
  }, [settings]);

  function updateSettings(patch: Partial<ReaderSettings>) {
    setSettings((prev) => ({ ...prev, ...patch }));
  }

  // Clear the "Copied" timer on unmount.
  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const paragraphs = useMemo(() => splitParagraphs(summaryText), [summaryText]);
  // Rich HTML (already whitelisted server-side by the sidecar's rich_text
  // sanitizer — no attributes beyond a[href] survive) replaces the plain
  // paragraph rendering so bold / headings / lists / tables come through.
  const richHtml = summaryHtml && summaryHtml.trim() ? summaryHtml : null;

  function handleCopy() {
    const text = `${chapterTitle}\n\n${summaryText}`;
    copyText(text)
      .then(() => {
        setCopied(true);
        if (copyTimerRef.current !== null) {
          window.clearTimeout(copyTimerRef.current);
        }
        copyTimerRef.current = window.setTimeout(() => setCopied(false), 2000);
      })
      .catch(() => {
        toast({
          variant: 'error',
          title: 'Copy failed',
          description: 'Clipboard is not available in this context.',
        });
      });
  }

  const familyCss = FONT_FAMILY_OPTIONS.find((o) => o.value === settings.fontFamily)?.css ?? '';

  return (
    <article
      className="reader"
      data-reader-theme={settings.theme}
      style={
        {
          '--reader-font-size': `${settings.fontSize}px`,
          '--reader-line-height': String(settings.lineHeight),
          '--reader-font-family': familyCss,
          '--reader-max-width': `${settings.maxWidth}px`,
        } as CSSProperties
      }
    >
      <header className="stack-sm">
        <span className="reader__meta">
          {novelTitle} · Chapter {chapterIndex}
          {summarizedAt ? ` · Summarized ${formatDate(summarizedAt)}` : ''}
        </span>
      </header>

      <div className="reader__body">
        {richHtml !== null ? (
          <div
            className="reader__rich"
            dangerouslySetInnerHTML={{ __html: richHtml }}
          />
        ) : (
          paragraphs.map((block, paragraphIndex) => (
            <p key={paragraphIndex}>
              {block.split('\n').map((line, lineIndex) => (
                <Fragment key={lineIndex}>
                  {lineIndex > 0 && <br />}
                  {line}
                </Fragment>
              ))}
            </p>
          ))
        )}
      </div>

      {/*
       * Floating control bar (item 5): sticky to the bottom of the reader
       * viewport so the chapter navigation + display controls are available
       * at every scroll position, not only at the end of the text.
       */}
      <div className="reader-toolbar">
        {settingsOpen && (
          <div className="reader-settings reader-settings--floating" aria-label="Reader display settings">
            <div className="reader-settings__row">
              <span className="reader-settings__label">Font</span>
              <div className="reader-settings__choices" role="group" aria-label="Font family">
                {FONT_FAMILY_OPTIONS.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    className={cx(
                      'reader-settings__choice',
                      settings.fontFamily === option.value && 'reader-settings__choice--active',
                    )}
                    aria-pressed={settings.fontFamily === option.value}
                    style={{ fontFamily: option.css }}
                    onClick={() => updateSettings({ fontFamily: option.value })}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="reader-settings__row">
              <span className="reader-settings__label">Text size</span>
              <input
                type="range"
                className="reader-settings__slider"
                min={FONT_SIZE_MIN}
                max={FONT_SIZE_MAX}
                step={1}
                value={settings.fontSize}
                aria-label="Text size in pixels"
                aria-valuetext={`${settings.fontSize} pixels`}
                onChange={(e) => updateSettings({ fontSize: Number(e.target.value) })}
              />
              <span className="reader-settings__value">{settings.fontSize}px</span>
            </div>

            <div className="reader-settings__row">
              <span className="reader-settings__label">Line spacing</span>
              <input
                type="range"
                className="reader-settings__slider"
                min={LINE_HEIGHT_MIN}
                max={LINE_HEIGHT_MAX}
                step={0.1}
                value={settings.lineHeight}
                aria-label="Line height"
                aria-valuetext={String(settings.lineHeight)}
                onChange={(e) => updateSettings({ lineHeight: Number(e.target.value) })}
              />
              <span className="reader-settings__value">{settings.lineHeight.toFixed(1)}</span>
            </div>

            <div className="reader-settings__row">
              <span className="reader-settings__label">Column width</span>
              <input
                type="range"
                className="reader-settings__slider"
                min={MAX_WIDTH_MIN}
                max={MAX_WIDTH_MAX}
                step={20}
                value={settings.maxWidth}
                aria-label="Column width"
                aria-valuetext={`${settings.maxWidth} pixels`}
                onChange={(e) => updateSettings({ maxWidth: Number(e.target.value) })}
              />
              <span className="reader-settings__value">{settings.maxWidth}px</span>
            </div>

            <div className="reader-settings__row">
              <span className="reader-settings__label">Paper</span>
              <div className="reader-settings__choices" role="group" aria-label="Reader paper theme">
                {THEME_OPTIONS.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    className={cx(
                      'reader-settings__choice',
                      settings.theme === option.value && 'reader-settings__choice--active',
                    )}
                    aria-pressed={settings.theme === option.value}
                    onClick={() => updateSettings({ theme: option.value })}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
        <div className="reader-toolbar__pill">
          <Button size="sm" variant="ghost" disabled={!hasPrev} onClick={onPrev} title="Previous chapter (←)">
            <ChevronLeftIcon size={13} />
            Prev
          </Button>
          <button
            type="button"
            className={cx('reader__size-btn', settingsOpen && 'reader__size-btn--active')}
            aria-pressed={settingsOpen}
            aria-label="Reader display settings"
            title="Display settings (font, size, spacing, paper)"
            onClick={() => setSettingsOpen((open) => !open)}
          >
            <SlidersIcon size={14} />
            Aa
          </button>
          <Button size="sm" variant="secondary" onClick={handleCopy} title="Copy the summary text">
            <CopyIcon size={13} />
            {copied ? 'Copied' : 'Copy'}
          </Button>
          <Button size="sm" variant="ghost" disabled={!hasNext} onClick={onNext} title="Next chapter (→)">
            Next
            <ChevronRightIcon size={13} />
          </Button>
          <span className="reader-toolbar__hint" aria-hidden>
            ← / →
          </span>
        </div>
      </div>
    </article>
  );
}
