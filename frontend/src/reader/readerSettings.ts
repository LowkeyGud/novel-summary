/**
 * readerSettings — the reader's persisted preferences (v5).
 *
 * One localStorage row (`ns.reader.settings.v3`) holds everything the reader
 * restores across sessions: typography, theme, layout mode, toolbar
 * placement, reading-speed estimate, TTS defaults and the configurable
 * keyboard shortcuts. Every load merges per-key over the defaults so a
 * corrupted or partial row degrades to sane values instead of breaking the
 * reader (same defensive pattern as the app theme + panel width settings).
 */

export type ReaderFontFamily = 'serif' | 'sans' | 'dyslexic' | 'mono' | 'literata' | 'atkinson';
export type ReaderTheme = 'light' | 'dark' | 'sepia' | 'custom';
export type ReadingMode = 'scroll' | 'paged';
export type ToolbarPosition = 'top' | 'bottom' | 'hidden';

/** Which pane(s) the reader shows — "Original + Summary synchronized". */
export type ViewMode = 'summary' | 'original' | 'split';

export interface CustomThemeColors {
  background: string;
  text: string;
  accent: string;
}

export interface ReaderSettings {
  fontFamily: ReaderFontFamily;
  fontSize: number; // px, 14–30
  lineHeight: number; // 1.4–2.4
  paragraphSpacing: number; // em, 0.4–2.5
  maxWidth: number; // px, 520–1600
  textAlign: 'left' | 'justify';
  hyphens: boolean;
  bionicReading: boolean;
  focusLine: boolean;
  /**
   * Reader v4: use the pane's FULL width instead of a measure cap. This is
   * the "the column leaves huge empty margins on a wide screen" fix — the
   * cap stays for people who want short lines.
   */
  fitPane: boolean;
  /** Horizontal breathing room inside each pane, px 8–64. */
  panePadding: number;
  theme: ReaderTheme;
  customColors: CustomThemeColors;
  /** Continuous scrolling or paginated pages. */
  readingMode: ReadingMode;
  /** Where the reader toolbar lives (hidden = distraction-free). */
  toolbar: ToolbarPosition;
  /** Reading-speed estimate for the time-left chip (words per minute). */
  wpm: number;
  // --- Split view upgrades ------------------------------------------------
  /** Keep summary and original pane scroll positions synchronized. */
  syncScroll: boolean;
  /** Swap positions of Summary and Original panes. */
  swapPanes: boolean;
  // --- Focus features -----------------------------------------------------
  /** Auto-hide toolbar/chrome on 3s inactivity. */
  autoHideChrome: boolean;
  /** Tap/click left 20% / right 20% to turn page or scroll. */
  tapZones: boolean;
  // --- TTS defaults -------------------------------------------------------
  /** `system` = OS voices (offline), `neural` = edge-tts via the sidecar. */
  ttsEngine: 'system' | 'neural';
  /** Web Speech voiceURI for the system engine. */
  ttsVoiceURI: string | null;
  /** Edge short-name for the neural engine (null = engine default). */
  ttsNeuralVoice: string | null;
  ttsRate: number; // 0.5–3
  ttsPitch: number; // 0.5–1.5
  ttsAutoAdvance: boolean;
  // --- Power-user Text & Layout -------------------------------------------
  fontWeight: number; // 300–800
  customFontName: string;
  customFontDataUrl: string;
  letterSpacing: number; // em, -0.05..0.2
  wordSpacing: number; // em, -0.1..0.4
  firstLineIndent: boolean;
  dropCaps: boolean;
  hyphenationLang: string;
  sceneBreakGlyph: string;
  textWidthCh: number; // 40..120
  marginTop: number;
  marginBottom: number;
  marginLeft: number;
  marginRight: number;
  pagedColumns: 1 | 2 | 'auto';
  // --- Display ------------------------------------------------------------
  dimOverlay: number; // 0..0.7
  warmFilter: number; // 0..1
  warmFilterSchedule: boolean;
  warmFilterStart: string;
  warmFilterEnd: string;
  invertImages: boolean;
  customCss: string;
  cursorAutoHide: boolean;
  pageBackground: 'solid' | 'paper' | 'gradient';
  // --- Scrolling ----------------------------------------------------------
  smoothScroll: boolean;
  smoothScrollDuration: number; // ms
  scrollStepUnit: 'lines' | 'percent';
  scrollStepValue: number;
  wheelSensitivity: number;
  autoScrollSpeed: number; // px/s
  autoScrollRamp: boolean;
  paragraphSnap: boolean;
  overscrollNextChapter: boolean;
  // --- Pages --------------------------------------------------------------
  pageTurnAnimation: 'none' | 'slide' | 'fade';
  tapZoneLeftAction: 'prev' | 'next' | 'none';
  tapZoneRightAction: 'prev' | 'next' | 'none';
  tapZoneCenterAction: 'toolbar' | 'none';
  rtl: boolean;
  pageGap: number;
  pageNumberFormat: 'x-of-y' | 'percent' | 'none';
  // --- Status bar ---------------------------------------------------------
  statusBarPosition: 'top' | 'bottom' | 'hidden';
  statusBarOpacity: number;
  statusBarItems: {
    chapterTitle: boolean;
    percentRead: boolean;
    timeLeft: boolean;
    clock: boolean;
    sessionTimer: boolean;
  };
  // --- Navigation & Summary -----------------------------------------------
  rememberLastView: boolean;
  chapterEndBehavior: 'stop' | 'auto-next' | 'ask';
  markReadAtPercent: number;
  summaryCollapsibleSections: boolean;
  summaryFontScale: number;
  summaryDensity: 'compact' | 'comfortable';
  // --- Configurable keyboard shortcuts ------------------------------------
  shortcuts: Record<ReaderAction, string>;
}

/** Reader actions a keyboard shortcut can bind to. */
export type ReaderAction =
  | 'prevChapter'
  | 'nextChapter'
  | 'closeReader'
  | 'switchPane'
  | 'fullscreen'
  | 'cycleMode'
  | 'togglePaged'
  | 'ttsPlayPause'
  | 'bookmark'
  | 'autoScroll'
  | 'chapterSearch'
  | 'annotations'
  | 'settingsPanel'
  | 'ttsPrevSentence'
  | 'ttsNextSentence'
  | 'tableOfContents'
  | 'reSummarize'
  | 'swapPanes'
  | 'statsModal';

export const READER_SETTINGS_KEY = 'ns.reader.settings.v3';

export const DEFAULT_SETTINGS: ReaderSettings = {
  fontFamily: 'literata',
  fontSize: 17,
  lineHeight: 1.7,
  paragraphSpacing: 1.0,
  maxWidth: 760,
  textAlign: 'left',
  hyphens: true,
  bionicReading: false,
  focusLine: false,
  fitPane: false,
  panePadding: 28,
  theme: 'light',
  customColors: { background: '#f7f1e8', text: '#2b2418', accent: '#8a5a2b' },
  readingMode: 'scroll',
  toolbar: 'top',
  wpm: 220,
  syncScroll: true,
  swapPanes: false,
  autoHideChrome: false,
  tapZones: true,
  ttsEngine: 'system',
  ttsVoiceURI: null,
  ttsNeuralVoice: null,
  ttsRate: 1,
  ttsPitch: 1.0,
  ttsAutoAdvance: true,
  fontWeight: 400,
  customFontName: '',
  customFontDataUrl: '',
  letterSpacing: 0,
  wordSpacing: 0,
  firstLineIndent: false,
  dropCaps: false,
  hyphenationLang: 'en',
  sceneBreakGlyph: '***',
  textWidthCh: 68,
  marginTop: 24,
  marginBottom: 24,
  marginLeft: 28,
  marginRight: 28,
  pagedColumns: 'auto',
  dimOverlay: 0,
  warmFilter: 0,
  warmFilterSchedule: false,
  warmFilterStart: '20:00',
  warmFilterEnd: '07:00',
  invertImages: false,
  customCss: '',
  cursorAutoHide: false,
  pageBackground: 'solid',
  smoothScroll: true,
  smoothScrollDuration: 250,
  scrollStepUnit: 'percent',
  scrollStepValue: 85,
  wheelSensitivity: 1,
  autoScrollSpeed: 40,
  autoScrollRamp: true,
  paragraphSnap: false,
  overscrollNextChapter: false,
  pageTurnAnimation: 'slide',
  tapZoneLeftAction: 'prev',
  tapZoneRightAction: 'next',
  tapZoneCenterAction: 'toolbar',
  rtl: false,
  pageGap: 24,
  pageNumberFormat: 'x-of-y',
  statusBarPosition: 'bottom',
  statusBarOpacity: 0.9,
  statusBarItems: {
    chapterTitle: true,
    percentRead: true,
    timeLeft: true,
    clock: false,
    sessionTimer: false,
  },
  rememberLastView: true,
  chapterEndBehavior: 'ask',
  markReadAtPercent: 90,
  summaryCollapsibleSections: false,
  summaryFontScale: 1.0,
  summaryDensity: 'comfortable',
  shortcuts: {
    prevChapter: 'ArrowLeft',
    nextChapter: 'ArrowRight',
    closeReader: 'Escape',
    switchPane: 'Tab',
    fullscreen: 'f',
    cycleMode: 'm',
    togglePaged: 'p',
    ttsPlayPause: 't',
    bookmark: 'b',
    autoScroll: 'a',
    chapterSearch: 'c',
    annotations: 'n',
    settingsPanel: 's',
    ttsPrevSentence: 'shift+ArrowLeft',
    ttsNextSentence: 'shift+ArrowRight',
    tableOfContents: 'o',
    reSummarize: 'r',
    swapPanes: 'w',
    statsModal: 'g',
  },
};

export const FONT_FAMILY_OPTIONS: Array<{ value: ReaderFontFamily; label: string; css: string }> = [
  { value: 'literata', label: 'Literata (Open/Book)', css: '"Literata", Georgia, serif' },
  { value: 'atkinson', label: 'Atkinson (Hyperlegible)', css: '"Atkinson Hyperlegible", -apple-system, sans-serif' },
  { value: 'serif', label: 'Serif (Classic)', css: 'Georgia, "Iowan Old Style", "Palatino Linotype", serif' },
  { value: 'sans', label: 'Sans (Clean)', css: 'system-ui, "Segoe UI", -apple-system, sans-serif' },
  { value: 'dyslexic', label: 'Readable', css: '"Verdana", "Tahoma", "Comic Sans MS", sans-serif' },
  { value: 'mono', label: 'Mono', css: '"Cascadia Code", "Consolas", monospace' },
];

export const THEME_OPTIONS: Array<{ value: ReaderTheme; label: string }> = [
  { value: 'light', label: 'Light' },
  { value: 'dark', label: 'Dark' },
  { value: 'sepia', label: 'Sepia' },
  { value: 'custom', label: 'Custom' },
];

/**
 * Self-contained paper themes.
 *
 * These hex values are the single source of truth for the reader's
 * `--pane-*` surface tokens in `reader.css`, and they give the WCAG badge
 * real colors to compare. Passing `var(--token)` strings into the contrast
 * math parsed to nothing and reported a false 1:1 failure for every theme.
 */
export interface PaneThemeColors {
  background: string;
  surface: string;
  text: string;
  textMuted: string;
  border: string;
  accent: string;
}

export const PANE_THEME_COLORS: Record<Exclude<ReaderTheme, 'custom'>, PaneThemeColors> = {
  light: {
    background: '#fbf9f4',
    surface: '#ffffff',
    text: '#201c16',
    textMuted: '#6a6157',
    border: '#e5dfd4',
    accent: '#8a5a2b',
  },
  dark: {
    background: '#16141c',
    surface: '#1f1c28',
    text: '#e8e4f0',
    textMuted: '#a6a0b8',
    border: '#2f2a3c',
    accent: '#a9b6ff',
  },
  sepia: {
    background: '#f4ecd8',
    surface: '#fdfaf2',
    text: '#32281a',
    textMuted: '#6f5f45',
    border: '#ddd0b4',
    accent: '#8a5a2b',
  },
};

/** The text/background pair the WCAG AA badge must evaluate. */
export function contrastPair(
  theme: ReaderTheme,
  customColors: CustomThemeColors,
): { text: string; background: string } {
  if (theme === 'custom') {
    return { text: customColors.text, background: customColors.background };
  }
  const colors = PANE_THEME_COLORS[theme];
  return { text: colors.text, background: colors.background };
}

export const HIGHLIGHT_COLORS: Array<{ value: HighlightColorKey; label: string; swatch: string }> = [
  { value: 'yellow', label: 'Yellow', swatch: '#f5d76e' },
  { value: 'green', label: 'Green', swatch: '#a9dfbf' },
  { value: 'blue', label: 'Blue', swatch: '#aed6f1' },
  { value: 'pink', label: 'Pink', swatch: '#f5b7b1' },
  { value: 'purple', label: 'Purple', swatch: '#d2b4de' },
];

export type HighlightColorKey = 'yellow' | 'green' | 'blue' | 'pink' | 'purple';

const FONT_SIZE_MIN = 14;
const FONT_SIZE_MAX = 30;
const LINE_HEIGHT_MIN = 1.2;
const LINE_HEIGHT_MAX = 2.4;
const PARA_SPACING_MIN = 0.4;
const PARA_SPACING_MAX = 2.5;
const MAX_WIDTH_MIN = 520;
const MAX_WIDTH_MAX = 1600;
const PANE_PADDING_MIN = 8;
const PANE_PADDING_MAX = 64;
const WPM_MIN = 100;
const WPM_MAX = 500;
const TTS_RATE_MIN = 0.5;
const TTS_RATE_MAX = 3;
const TTS_PITCH_MIN = 0.5;
const TTS_PITCH_MAX = 1.5;

function oneOf<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value)
    ? (value as T)
    : fallback;
}

function clampNumber(value: unknown, min: number, max: number, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.min(max, Math.max(min, value))
    : fallback;
}

const ACTION_KEYS = Object.keys(DEFAULT_SETTINGS.shortcuts) as ReaderAction[];

/** Defensive load: missing/corrupted storage → defaults, merged per-key. */
export function loadReaderSettings(): ReaderSettings {
  try {
    const raw = window.localStorage.getItem(READER_SETTINGS_KEY);
    if (!raw) return structuredDefaults();
    const parsed: unknown = JSON.parse(raw);
    if (parsed === null || typeof parsed !== 'object') return structuredDefaults();
    const merged = structuredDefaults() as unknown as Record<string, unknown>;
    const source = parsed as Record<string, unknown>;
    merged.fontFamily = oneOf(
      source.fontFamily,
      FONT_FAMILY_OPTIONS.map((o) => o.value),
      DEFAULT_SETTINGS.fontFamily,
    );
    merged.fontSize = clampNumber(source.fontSize, FONT_SIZE_MIN, FONT_SIZE_MAX, DEFAULT_SETTINGS.fontSize);
    merged.lineHeight = clampNumber(source.lineHeight, LINE_HEIGHT_MIN, LINE_HEIGHT_MAX, DEFAULT_SETTINGS.lineHeight);
    merged.paragraphSpacing = clampNumber(source.paragraphSpacing, PARA_SPACING_MIN, PARA_SPACING_MAX, DEFAULT_SETTINGS.paragraphSpacing);
    merged.maxWidth = clampNumber(source.maxWidth, MAX_WIDTH_MIN, MAX_WIDTH_MAX, DEFAULT_SETTINGS.maxWidth);
    merged.textAlign = source.textAlign === 'justify' ? 'justify' : 'left';
    merged.hyphens = typeof source.hyphens === 'boolean' ? source.hyphens : DEFAULT_SETTINGS.hyphens;
    merged.bionicReading = typeof source.bionicReading === 'boolean' ? source.bionicReading : DEFAULT_SETTINGS.bionicReading;
    merged.focusLine = typeof source.focusLine === 'boolean' ? source.focusLine : DEFAULT_SETTINGS.focusLine;
    merged.panePadding = clampNumber(source.panePadding, PANE_PADDING_MIN, PANE_PADDING_MAX, DEFAULT_SETTINGS.panePadding);
    merged.theme = oneOf(source.theme, THEME_OPTIONS.map((o) => o.value), DEFAULT_SETTINGS.theme);
    const colors = (source.customColors ?? {}) as Record<string, unknown>;
    merged.customColors = {
      background:
        typeof colors.background === 'string' ? colors.background : DEFAULT_SETTINGS.customColors.background,
      text: typeof colors.text === 'string' ? colors.text : DEFAULT_SETTINGS.customColors.text,
      accent: typeof colors.accent === 'string' ? colors.accent : DEFAULT_SETTINGS.customColors.accent,
    };
    merged.readingMode = oneOf(source.readingMode, ['scroll', 'paged'], DEFAULT_SETTINGS.readingMode);
    merged.toolbar = oneOf(source.toolbar, ['top', 'bottom', 'hidden'], DEFAULT_SETTINGS.toolbar);
    merged.wpm = clampNumber(source.wpm, WPM_MIN, WPM_MAX, DEFAULT_SETTINGS.wpm);
    merged.fitPane = typeof source.fitPane === 'boolean' ? source.fitPane : DEFAULT_SETTINGS.fitPane;
    merged.syncScroll = typeof source.syncScroll === 'boolean' ? source.syncScroll : DEFAULT_SETTINGS.syncScroll;
    merged.swapPanes = typeof source.swapPanes === 'boolean' ? source.swapPanes : DEFAULT_SETTINGS.swapPanes;
    merged.autoHideChrome = typeof source.autoHideChrome === 'boolean' ? source.autoHideChrome : DEFAULT_SETTINGS.autoHideChrome;
    merged.tapZones = typeof source.tapZones === 'boolean' ? source.tapZones : DEFAULT_SETTINGS.tapZones;
    merged.ttsEngine = source.ttsEngine === 'neural' ? 'neural' : 'system';
    merged.ttsVoiceURI = typeof source.ttsVoiceURI === 'string' ? source.ttsVoiceURI : null;
    merged.ttsNeuralVoice =
      typeof source.ttsNeuralVoice === 'string' ? source.ttsNeuralVoice : null;
    merged.ttsRate = clampNumber(source.ttsRate, TTS_RATE_MIN, TTS_RATE_MAX, DEFAULT_SETTINGS.ttsRate);
    merged.ttsPitch = clampNumber(source.ttsPitch, TTS_PITCH_MIN, TTS_PITCH_MAX, DEFAULT_SETTINGS.ttsPitch);
    merged.ttsAutoAdvance =
      typeof source.ttsAutoAdvance === 'boolean' ? source.ttsAutoAdvance : DEFAULT_SETTINGS.ttsAutoAdvance;
    const shortcuts = (source.shortcuts ?? {}) as Record<string, unknown>;
    const nextShortcuts = { ...DEFAULT_SETTINGS.shortcuts };
    for (const action of ACTION_KEYS) {
      const binding = shortcuts[action];
      if (typeof binding === 'string' && binding.length > 0 && binding.length <= 32) {
        nextShortcuts[action] = binding;
      }
    }
    merged.shortcuts = nextShortcuts;
    return merged as unknown as ReaderSettings;
  } catch {
    return structuredDefaults();
  }
}

function structuredDefaults(): ReaderSettings {
  return {
    ...DEFAULT_SETTINGS,
    customColors: { ...DEFAULT_SETTINGS.customColors },
    shortcuts: { ...DEFAULT_SETTINGS.shortcuts },
  };
}

export function saveReaderSettings(settings: ReaderSettings): void {
  try {
    window.localStorage.setItem(READER_SETTINGS_KEY, JSON.stringify(settings));
  } catch {
    // Persistence is best-effort — the session settings still apply.
  }
}

// ---------------------------------------------------------------------------
// Per-novel overrides
// ---------------------------------------------------------------------------

export const NOVEL_SETTINGS_PREFIX = 'ns.reader.novel.';

export function loadNovelOverrides(novelId: number): Partial<ReaderSettings> | null {
  try {
    const raw = window.localStorage.getItem(`${NOVEL_SETTINGS_PREFIX}${novelId}`);
    if (!raw) return null;
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function saveNovelOverrides(novelId: number, overrides: Partial<ReaderSettings> | null): void {
  try {
    const key = `${NOVEL_SETTINGS_PREFIX}${novelId}`;
    if (overrides === null) {
      window.localStorage.removeItem(key);
    } else {
      window.localStorage.setItem(key, JSON.stringify(overrides));
    }
  } catch {
    // best-effort
  }
}

// ---------------------------------------------------------------------------
// Contrast checking (WCAG AA)
// ---------------------------------------------------------------------------

function parseHexColor(hex: string): [number, number, number] | null {
  let clean = hex.replace(/^#/, '').trim();
  if (clean.length === 3) {
    clean = clean.split('').map((c) => c + c).join('');
  }
  if (clean.length !== 6) return null;
  const num = parseInt(clean, 16);
  if (Number.isNaN(num)) return null;
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function channelLuminance(value: number): number {
  const srgb = value / 255;
  return srgb <= 0.03928 ? srgb / 12.92 : Math.pow((srgb + 0.055) / 1.055, 2.4);
}

export function getRelativeLuminance(hex: string): number {
  const rgb = parseHexColor(hex);
  if (!rgb) return 0.5;
  return 0.2126 * channelLuminance(rgb[0]) + 0.7152 * channelLuminance(rgb[1]) + 0.0722 * channelLuminance(rgb[2]);
}

/**
 * Calculates WCAG 2.1 contrast ratio between two hex colors.
 * Returns ratio in range [1, 21].
 */
export function getContrastRatio(color1: string, color2: string): number {
  const l1 = getRelativeLuminance(color1);
  const l2 = getRelativeLuminance(color2);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return Number(((lighter + 0.05) / (darker + 0.05)).toFixed(2));
}

export interface WcagRating {
  ratio: number;
  passAA: boolean; // 4.5:1 for body text
  passAALarge: boolean; // 3.0:1 for large text
  passAAA: boolean; // 7.0:1
}

export function evaluateContrast(textColor: string, bgColor: string): WcagRating {
  const ratio = getContrastRatio(textColor, bgColor);
  return {
    ratio,
    passAA: ratio >= 4.5,
    passAALarge: ratio >= 3.0,
    passAAA: ratio >= 7.0,
  };
}

// ---------------------------------------------------------------------------
// Keyboard bindings & Conflict detection
// ---------------------------------------------------------------------------

const MODIFIER_LABELS: Record<string, string> = {
  ctrl: 'Ctrl',
  alt: 'Alt',
  shift: 'Shift',
  meta: 'Meta',
};

/** Human label for a stored binding ("ctrl+shift+s" → "Ctrl + Shift + S"). */
export function formatBinding(binding: string): string {
  return binding
    .split('+')
    .map((part) => MODIFIER_LABELS[part.toLowerCase()] ?? part.toUpperCase())
    .join(' + ');
}

/**
 * Match a KeyboardEvent against a binding string ("ctrl+alt+p", "ArrowRight",
 * "Escape", "t"). Modifiers are order-insensitive; the final segment is the
 * key (compared case-insensitively, so "t" matches "T" with/without Shift).
 */
export function bindingMatches(event: KeyboardEvent, binding: string): boolean {
  const parts = binding.toLowerCase().split('+').filter(Boolean);
  const key = parts.pop() ?? '';
  const wantCtrl = parts.includes('ctrl') || parts.includes('meta');
  const wantAlt = parts.includes('alt');
  const wantShift = parts.includes('shift');
  if (wantCtrl !== (event.ctrlKey || event.metaKey)) return false;
  if (wantAlt !== event.altKey) return false;
  if (wantShift !== event.shiftKey) return false;
  return event.key.toLowerCase() === key;
}

/** Normalize a freshly recorded keydown into a binding string (null = ignore). */
export function bindingFromEvent(event: KeyboardEvent): string | null {
  const key = event.key;
  if (key === 'Escape' || /^(Control|Alt|Shift|Meta)$/.test(key)) return null; // bare modifiers
  const parts: string[] = [];
  if (event.ctrlKey || event.metaKey) parts.push('ctrl');
  if (event.altKey) parts.push('alt');
  if (event.shiftKey && key.length !== 1) parts.push('shift'); // letters carry shift implicitly
  parts.push(key.length === 1 ? key.toLowerCase() : key);
  return parts.join('+');
}

/**
 * Detect if a keybinding is already assigned to another reader action.
 * Returns the conflicting action name, or null if no conflict.
 */
export function findShortcutConflict(
  shortcuts: Record<ReaderAction, string>,
  targetAction: ReaderAction,
  newBinding: string,
): ReaderAction | null {
  const normalize = (b: string) => {
    const parts = b.toLowerCase().split('+').filter(Boolean);
    const key = parts.pop() ?? '';
    parts.sort();
    return [...parts, key].join('+');
  };
  const targetNorm = normalize(newBinding);

  for (const [action, binding] of Object.entries(shortcuts) as Array<[ReaderAction, string]>) {
    if (action === targetAction) continue;
    if (normalize(binding) === targetNorm) {
      return action;
    }
  }
  return null;
}

/** The Settings cheatsheet group for the reader (mirrors DEFAULT bindings). */
export const READER_ACTION_LABELS: Record<ReaderAction, string> = {
  prevChapter: 'Previous chapter',
  nextChapter: 'Next chapter',
  closeReader: 'Close the reader',
  switchPane: 'Switch active pane (Split mode)',
  fullscreen: 'Toggle fullscreen',
  cycleMode: 'Cycle Summary / Original / Split',
  togglePaged: 'Toggle scrolling / pages',
  ttsPlayPause: 'Play / pause read aloud',
  bookmark: 'Bookmark this position',
  autoScroll: 'Toggle automatic scrolling',
  chapterSearch: 'Quick chapter search',
  annotations: 'Open the annotations collection',
  settingsPanel: 'Open reader display settings',
  ttsPrevSentence: 'Read aloud: previous sentence',
  ttsNextSentence: 'Read aloud: next sentence',
  tableOfContents: 'Toggle the table of contents',
  reSummarize: 'Re-summarize this chapter',
  swapPanes: 'Swap Summary and Original panes',
  statsModal: 'View reading statistics and goals',
};
