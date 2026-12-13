/**
 * ReaderSettingsPanel — a right-anchored settings side sheet.
 *
 * Five tabs only — Appearance, Typography, Layout, Read Aloud, Keyboard —
 * so switching sections never changes the sheet height and the close button
 * never moves. Every control here is backed by a real consumer in the
 * reader; there are no decorative rows. All mutations go through
 * `applyChange` so Appearance, Typography and Read Aloud are undoable too,
 * and `Ctrl/Cmd+Z` is ignored while a text field owns the keyboard.
 *
 * `Search settings…` filters individual setting labels, descriptions and
 * keywords across all five tabs, not just tab names.
 */

import { useEffect, useRef, useState, type ReactNode } from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  Keyboard as KeyboardIcon,
  LayoutPanelLeft,
  MoreHorizontal,
  Palette,
  Printer,
  Search,
  Type as TypeIcon,
  Undo2,
  Volume2,
  X,
  type LucideIcon,
} from 'lucide-react';
import { cx } from '../lib/cx';
import * as dataService from '../lib/dataService';
import type { TtsEngineInfo } from '../../../contracts/entities';
import { isTextEntryTarget } from '../lib/shortcuts';
import {
  DEFAULT_SETTINGS,
  FONT_FAMILY_OPTIONS,
  READER_ACTION_LABELS,
  THEME_OPTIONS,
  bindingFromEvent,
  contrastPair,
  evaluateContrast,
  findShortcutConflict,
  formatBinding,
  type ReaderAction,
  type ReaderSettings,
} from './readerSettings';
import {
  exportProfilesJson,
  importProfilesJson,
  loadProfiles,
  saveProfiles,
  type ReadingProfile,
} from './readingProfiles';
import { formatBionicHtml } from './bionicReading';

export interface ReaderSettingsPanelProps {
  open: boolean;
  settings: ReaderSettings;
  voices: Array<{ uri: string; name: string; lang: string; natural?: boolean }>;
  neuralVoices?: Array<{ id: string; name: string; locale: string }>;
  neuralAvailable?: boolean;
  novelId?: number;
  hasNovelOverride?: boolean;
  onToggleNovelOverride?: (enable: boolean) => void;
  onChange: (patch: Partial<ReaderSettings>) => void;
  /** Re-fetch the neural voice catalogue after a pack install/remove. */
  onTtsVoicesChanged?: () => void;
  /** Section to select when the panel mounts (e.g. `keys` from `? Keys`). */
  initialTab?: SectionId;
  onClose: () => void;
}

/** The five sections of the sheet. */
export type SectionId = 'appearance' | 'typography' | 'layout' | 'tts' | 'keys';

interface TabMeta {
  id: SectionId;
  label: string;
  icon: LucideIcon;
}

const TABS: TabMeta[] = [
  { id: 'appearance', label: 'Appearance', icon: Palette },
  { id: 'typography', label: 'Typography', icon: TypeIcon },
  { id: 'layout', label: 'Layout', icon: LayoutPanelLeft },
  { id: 'tts', label: 'Read Aloud', icon: Volume2 },
  { id: 'keys', label: 'Keyboard', icon: KeyboardIcon },
];

/** One searchable setting row: label + keywords + the control it renders. */
interface SettingDef {
  id: string;
  label: string;
  /** Short helper line under the label. */
  description?: string;
  /** Extra words the settings search should match. */
  keywords?: string;
  /** Control spans both columns (selects, packs, textareas). */
  wide?: boolean;
  control: ReactNode;
}

interface SectionDef {
  id: string;
  title: string;
  /** Render as a collapsed `<details>` disclosure in normal (non-search) view. */
  collapsible?: boolean;
  settings: SettingDef[];
}

interface TabDef extends TabMeta {
  sections: SectionDef[];
}

// --- Small themed controls -------------------------------------------------

function ChoiceGroup<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: Array<{ value: T; label: string }>;
  onChange: (next: T) => void;
}) {
  return (
    <div className="reader-settings__choices" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          className={cx(
            'reader-settings__choice',
            value === option.value && 'reader-settings__choice--active',
          )}
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

function RangeControl({
  label,
  value,
  min,
  max,
  step,
  display,
  disabled,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  display: string;
  disabled?: boolean;
  onChange: (next: number) => void;
}) {
  return (
    <div className="reader-settings__control-group">
      <input
        type="range"
        className="reader-settings__range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        aria-label={label}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <span className="reader-settings__value">{display}</span>
    </div>
  );
}

function Toggle({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <input
      type="checkbox"
      className="reader-settings__checkbox"
      checked={checked}
      aria-label={label}
      onChange={(e) => onChange(e.target.checked)}
    />
  );
}

/** Renders a stored binding as one `<kbd>` chip per key. */
function Keycaps({ binding }: { binding: string }) {
  const parts = formatBinding(binding).split(' + ');
  return (
    <span className="reader-settings__keycaps">
      {parts.map((part) => (
        <kbd key={part} className="reader-settings__keycap">
          {part}
        </kbd>
      ))}
    </span>
  );
}

function SettingRow({ setting }: { setting: SettingDef }) {
  return (
    <div className={cx('reader-settings__row', setting.wide && 'reader-settings__row--wide')}>
      <div className="reader-settings__label-block">
        <span className="reader-settings__label">{setting.label}</span>
        {setting.description !== undefined && (
          <span className="reader-settings__hint">{setting.description}</span>
        )}
      </div>
      <div className="reader-settings__control">{setting.control}</div>
    </div>
  );
}

const CONTRAST_SAMPLE = 'The morning light spilled across the ancient library.';

export function ReaderSettingsPanel({
  open,
  settings,
  voices,
  neuralVoices = [],
  neuralAvailable = false,
  hasNovelOverride = false,
  onToggleNovelOverride,
  onChange,
  onTtsVoicesChanged,
  initialTab,
  onClose,
}: ReaderSettingsPanelProps) {
  const [tab, setTab] = useState<SectionId>(initialTab ?? 'appearance');
  const [searchQuery, setSearchQuery] = useState('');
  const [shortcutFilter, setShortcutFilter] = useState('');
  const [undoStack, setUndoStack] = useState<ReaderSettings[]>([]);
  const [profiles, setProfiles] = useState<ReadingProfile[]>(() => loadProfiles());
  const [profileSaveOpen, setProfileSaveOpen] = useState(false);
  const [newProfileName, setNewProfileName] = useState('');
  const [profileImportError, setProfileImportError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [recording, setRecording] = useState<ReaderAction | null>(null);
  const [conflictWarning, setConflictWarning] = useState<{
    targetAction: ReaderAction;
    conflictAction: ReaderAction;
    binding: string;
  } | null>(null);

  // `? Keys` opens the sheet directly on the Keyboard tab. The panel
  // unmounts on close, but re-opening from a different trigger must not keep
  // the stale section.
  useEffect(() => {
    if (initialTab !== undefined) setTab(initialTab);
  }, [initialTab]);

  // --- offline voice packs (local neural TTS) --------------------------------
  const [packs, setPacks] = useState<TtsEngineInfo[]>([]);
  const [packsError, setPacksError] = useState(false);
  const [installingPack, setInstallingPack] = useState<string | null>(null);
  const [packMessage, setPackMessage] = useState<string | null>(null);
  const pollRef = useRef<number | null>(null);

  const stopPackPolling = () => {
    if (pollRef.current !== null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  const loadPacks = async () => {
    try {
      const engines = await dataService.getTtsEngines();
      setPacks(engines.filter((e) => e.kind === 'local-neural'));
      setPacksError(false);
    } catch {
      setPacksError(true);
    }
  };

  useEffect(() => {
    if (open && tab === 'tts') {
      void loadPacks();
    } else {
      stopPackPolling();
    }
    return () => stopPackPolling();
  }, [open, tab]);

  const handleInstallPack = (pack: TtsEngineInfo) => {
    if (installingPack !== null) return;
    setPackMessage(null);
    setInstallingPack(pack.id);
    dataService
      .installTtsModel(pack.id)
      .then(() => {
        // The endpoint answers immediately; completion is tracked by polling
        // the installed flag (progress events are sidecar-log only).
        stopPackPolling();
        pollRef.current = window.setInterval(() => {
          void dataService
            .getTtsEngines()
            .then((engines) => {
              const target = engines.find((e) => e.id === pack.id);
              if (target?.installed) {
                stopPackPolling();
                setInstallingPack(null);
                setPackMessage(`${pack.name} installed.`);
                void loadPacks();
                onTtsVoicesChanged?.();
              }
            })
            .catch(() => undefined);
        }, 2000);
      })
      .catch((err: unknown) => {
        setInstallingPack(null);
        setPackMessage(err instanceof Error ? err.message : 'Install failed.');
      });
  };

  const handleRemovePack = (pack: TtsEngineInfo) => {
    setPackMessage(null);
    dataService
      .removeTtsModel(pack.id)
      .then(() => {
        void loadPacks();
        setPackMessage(`${pack.name} removed.`);
        onTtsVoicesChanged?.();
      })
      .catch((err: unknown) => {
        setPackMessage(err instanceof Error ? err.message : 'Remove failed.');
      });
  };

  // Every setting mutation — theme, typography, TTS included — lands here so
  // Undo restores it and nothing bypasses the history.
  const applyChange = (patch: Partial<ReaderSettings>) => {
    setUndoStack((prev) => [...prev.slice(-19), settings]);
    onChange(patch);
  };

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'z' || e.shiftKey) return;
      // Inside the search field / Custom CSS / a key recapture input, Ctrl+Z
      // belongs to the field's own undo history.
      if (isTextEntryTarget(e.target)) return;
      if (undoStack.length === 0) return;
      e.preventDefault();
      const prev = undoStack[undoStack.length - 1];
      setUndoStack((s) => s.slice(0, -1));
      onChange(prev);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, undoStack, onChange]);

  // Resolve the ACTUAL theme hexes: the contrast helper cannot parse
  // `var(--token)` strings, which reported a false 1:1 failure elsewhere.
  const contrastPairColors = contrastPair(settings.theme, settings.customColors);
  const contrast = evaluateContrast(contrastPairColors.text, contrastPairColors.background);
  const previewFont =
    FONT_FAMILY_OPTIONS.find((f) => f.value === settings.fontFamily)?.css ?? 'serif';

  function handleKeydownRecording(action: ReaderAction, event: React.KeyboardEvent) {
    event.preventDefault();
    event.stopPropagation();
    const binding = bindingFromEvent(event.nativeEvent);
    if (binding === null) return;

    const conflict = findShortcutConflict(settings.shortcuts, action, binding);
    if (conflict !== null) {
      setConflictWarning({ targetAction: action, conflictAction: conflict, binding });
      return;
    }

    setConflictWarning(null);
    applyChange({ shortcuts: { ...settings.shortcuts, [action]: binding } });
    setRecording(null);
  }

  function resolveConflict(swap: boolean) {
    if (!conflictWarning) return;
    const { targetAction, conflictAction, binding } = conflictWarning;
    const nextShortcuts = { ...settings.shortcuts };

    if (swap) {
      const oldTargetBinding = nextShortcuts[targetAction];
      nextShortcuts[targetAction] = binding;
      nextShortcuts[conflictAction] = oldTargetBinding;
    } else {
      nextShortcuts[targetAction] = binding;
      delete nextShortcuts[conflictAction];
    }

    applyChange({ shortcuts: nextShortcuts });
    setConflictWarning(null);
    setRecording(null);
  }

  function exportProfiles() {
    const blob = new Blob([exportProfilesJson(profiles)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'reader-profiles.json';
    anchor.click();
    URL.revokeObjectURL(url);
  }

  function saveCurrentProfile() {
    const name = newProfileName.trim();
    if (!name) return;
    const next = [...profiles, { id: `custom-${Date.now()}`, name, settings }];
    setProfiles(next);
    saveProfiles(next);
    setNewProfileName('');
    setProfileSaveOpen(false);
  }

  // --- setting model -------------------------------------------------------

  const shortcutRows: SettingDef[] = (
    Object.keys(READER_ACTION_LABELS) as ReaderAction[]
  ).map((action) => {
    const binding = settings.shortcuts[action] ?? '';
    const isRec = recording === action;
    return {
      id: `shortcut-${action}`,
      label: READER_ACTION_LABELS[action],
      keywords: `${binding} shortcut binding key`,
      control: isRec ? (
        <input
          type="text"
          autoFocus
          readOnly
          value="Press a key..."
          className="reader-settings__key-input"
          aria-label={`Recording a shortcut for ${READER_ACTION_LABELS[action]}`}
          onKeyDown={(e) => handleKeydownRecording(action, e)}
          onBlur={() => setRecording(null)}
        />
      ) : (
        <button
          type="button"
          className={cx(
            'reader-settings__key-btn',
            binding === '' && 'reader-settings__key-btn--unset',
          )}
          aria-label={`Change shortcut for ${READER_ACTION_LABELS[action]}`}
          onClick={() => {
            setConflictWarning(null);
            setRecording(action);
          }}
        >
          {binding ? <Keycaps binding={binding} /> : '(none)'}
        </button>
      ),
    };
  });

  const visibleShortcutRows = shortcutRows.filter((row) => {
    const q = shortcutFilter.trim().toLowerCase();
    if (q === '') return true;
    return `${row.label} ${row.keywords ?? ''}`.toLowerCase().includes(q);
  });

  const statusItems = settings.statusBarItems;

  const tabDefs: TabDef[] = [
    {
      ...TABS[0],
      sections: [
        {
          id: 'theme',
          title: 'Theme',
          settings: [
            {
              id: 'theme',
              label: 'Theme',
              keywords: 'light dark sepia custom paper colors',
              wide: true,
              control: (
                <ChoiceGroup
                  label="Reading theme"
                  value={settings.theme}
                  options={THEME_OPTIONS}
                  onChange={(theme) => applyChange({ theme })}
                />
              ),
            },
            ...(settings.theme === 'custom'
              ? [
                  {
                    id: 'custom-colors',
                    label: 'Custom colors',
                    description: `Contrast ${contrast.ratio}:1 — ${
                      contrast.passAA ? 'meets WCAG AA' : 'fails WCAG AA (4.5:1 needed)'
                    }`,
                    keywords: 'background text accent contrast wcag color',
                    wide: true,
                    control: (
                      <div className="reader-settings__custom-colors">
                        <div className="reader-settings__custom-color-row">
                          {(
                            [
                              ['background', 'Background'],
                              ['text', 'Text'],
                              ['accent', 'Accent'],
                            ] as Array<[keyof ReaderSettings['customColors'], string]>
                          ).map(([key, label]) => (
                            <label key={key} className="reader-settings__color-label">
                              <span>{label}</span>
                              <input
                                type="color"
                                value={settings.customColors[key]}
                                aria-label={`${label} color`}
                                onChange={(e) =>
                                  applyChange({
                                    customColors: { ...settings.customColors, [key]: e.target.value },
                                  })
                                }
                              />
                            </label>
                          ))}
                        </div>
                        <div
                          className={cx(
                            'reader-contrast-badge',
                            contrast.passAA ? 'reader-contrast--pass' : 'reader-contrast--fail',
                          )}
                        >
                          <span className="reader-contrast-badge__ratio">
                            Contrast ratio {contrast.ratio}:1
                          </span>
                          <span className="reader-contrast-badge__status">
                            {contrast.passAA
                              ? 'Meets WCAG AA (4.5:1)'
                              : 'Fails WCAG AA — 4.5:1 needed for body text'}
                          </span>
                        </div>
                      </div>
                    ),
                  },
                ]
              : []),
          ],
        },
        {
          id: 'advanced',
          title: 'Advanced',
          collapsible: true,
          settings: [
            {
              id: 'custom-css',
              label: 'Custom CSS',
              description: 'Sandboxed styles injected into each reading pane.',
              keywords: 'stylesheet css styling sandbox',
              wide: true,
              control: (
                <textarea
                  className="reader-settings__textarea"
                  rows={4}
                  value={settings.customCss}
                  aria-label="Custom CSS"
                  placeholder=".reader-pane p { letter-spacing: 0.01em; }"
                  onChange={(e) => applyChange({ customCss: e.target.value })}
                />
              ),
            },
            {
              id: 'reset',
              label: 'Reset all settings',
              description: 'Restores every reader default (theme, type, layout, shortcuts).',
              keywords: 'default restore factory reset',
              wide: true,
              control: (
                <button
                  type="button"
                  className="reader-settings__danger"
                  onClick={() => applyChange(DEFAULT_SETTINGS)}
                >
                  Reset to defaults
                </button>
              ),
            },
          ],
        },
      ],
    },
    {
      ...TABS[1],
      sections: [
        {
          id: 'type',
          title: 'Type',
          settings: [
            {
              id: 'font-family',
              label: 'Font family',
              keywords: 'typeface font type text literata atkinson serif sans',
              wide: true,
              control: (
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
                      onClick={() => applyChange({ fontFamily: option.value })}
                    >
                      {option.label}
                    </button>
                  ))}
                </div>
              ),
            },
            {
              id: 'font-size',
              label: 'Text size',
              keywords: 'font size px bigger smaller',
              control: (
                <RangeControl
                  label="Text size in pixels"
                  value={settings.fontSize}
                  min={14}
                  max={30}
                  step={1}
                  display={`${settings.fontSize}px`}
                  onChange={(fontSize) => applyChange({ fontSize })}
                />
              ),
            },
            {
              id: 'line-height',
              label: 'Line height',
              keywords: 'leading spacing lines',
              control: (
                <RangeControl
                  label="Line height"
                  value={settings.lineHeight}
                  min={1.2}
                  max={2.4}
                  step={0.1}
                  display={settings.lineHeight.toFixed(1)}
                  onChange={(lineHeight) => applyChange({ lineHeight })}
                />
              ),
            },
            {
              id: 'paragraph-spacing',
              label: 'Paragraph spacing',
              keywords: 'gap between paragraphs em',
              control: (
                <RangeControl
                  label="Paragraph spacing"
                  value={settings.paragraphSpacing}
                  min={0.4}
                  max={2.5}
                  step={0.1}
                  display={`${settings.paragraphSpacing.toFixed(1)}em`}
                  onChange={(paragraphSpacing) => applyChange({ paragraphSpacing })}
                />
              ),
            },
            {
              id: 'text-align',
              label: 'Text alignment',
              keywords: 'align justify left ragged',
              control: (
                <ChoiceGroup
                  label="Text alignment"
                  value={settings.textAlign}
                  options={[
                    { value: 'left', label: 'Left' },
                    { value: 'justify', label: 'Justify' },
                  ]}
                  onChange={(next) => applyChange({ textAlign: next })}
                />
              ),
            },
            {
              id: 'hyphenation',
              label: 'Hyphenation',
              description: 'Break long words at line ends instead of stretching lines.',
              keywords: 'hyphens hy-phen-ation word breaks',
              control: (
                <Toggle
                  label="Automatic hyphenation"
                  checked={settings.hyphens}
                  onChange={(hyphens) => applyChange({ hyphens })}
                />
              ),
            },
            {
              id: 'bionic',
              label: 'Bionic reading',
              description: 'Bold fixation points at the start of words.',
              keywords: 'bionic fixation bold reading aid',
              control: (
                <Toggle
                  label="Bionic reading mode"
                  checked={settings.bionicReading}
                  onChange={(bionicReading) => applyChange({ bionicReading })}
                />
              ),
            },
            {
              id: 'focus-line',
              label: 'Focus-line mode',
              description: 'Dim everything but the line you are reading.',
              keywords: 'focus line dim spotlight',
              control: (
                <Toggle
                  label="Focus-line mode"
                  checked={settings.focusLine}
                  onChange={(focusLine) => applyChange({ focusLine })}
                />
              ),
            },
          ],
        },
        {
          id: 'column',
          title: 'Column',
          settings: [
            {
              id: 'max-width',
              label: 'Column width',
              description: 'Measure cap for each reading pane.',
              keywords: 'width measure column px',
              control: (
                <RangeControl
                  label="Column width"
                  value={settings.maxWidth}
                  min={520}
                  max={1600}
                  step={20}
                  display={`${settings.maxWidth}px`}
                  disabled={settings.fitPane}
                  onChange={(maxWidth) => applyChange({ maxWidth })}
                />
              ),
            },
            {
              id: 'fit-pane',
              label: 'Fit the full pane',
              description: 'Use the whole pane width instead of the measure cap.',
              keywords: 'fit pane wide full width margins',
              control: (
                <Toggle
                  label="Use full pane width"
                  checked={settings.fitPane}
                  onChange={(fitPane) => applyChange({ fitPane })}
                />
              ),
            },
            {
              id: 'margins',
              label: 'Margins',
              description: 'Horizontal breathing room inside each pane.',
              keywords: 'padding margins gutter side space',
              control: (
                <RangeControl
                  label="Pane margins"
                  value={settings.panePadding}
                  min={8}
                  max={64}
                  step={4}
                  display={`${settings.panePadding}px`}
                  onChange={(panePadding) => applyChange({ panePadding })}
                />
              ),
            },
            ...(onToggleNovelOverride
              ? [
                  {
                    id: 'novel-override',
                    label: 'Per-novel styling',
                    description: 'Save these typography choices for this novel only.',
                    keywords: 'override per novel book save',
                    control: (
                      <Toggle
                        label="Save overrides for this novel only"
                        checked={hasNovelOverride}
                        onChange={(enable) => onToggleNovelOverride(enable)}
                      />
                    ),
                  },
                ]
              : []),
            {
              id: 'preview',
              label: 'Live preview',
              keywords: 'preview sample text example',
              wide: true,
              control: (
                <div className="reader-settings__preview-box">
                  <div
                    className="reader-settings__preview-content"
                    style={{
                      fontFamily: previewFont,
                      fontSize: `${settings.fontSize}px`,
                      lineHeight: settings.lineHeight,
                      textAlign: settings.textAlign,
                      hyphens: settings.hyphens ? 'auto' : 'manual',
                    }}
                    dangerouslySetInnerHTML={{
                      __html: settings.bionicReading
                        ? formatBionicHtml(CONTRAST_SAMPLE)
                        : CONTRAST_SAMPLE,
                    }}
                  />
                </div>
              ),
            },
          ],
        },
      ],
    },
    {
      ...TABS[2],
      sections: [
        {
          id: 'reading',
          title: 'Reading',
          settings: [
            {
              id: 'reading-mode',
              label: 'Reading mode',
              keywords: 'scroll paged pages continuous',
              wide: true,
              control: (
                <ChoiceGroup
                  label="Reading mode"
                  value={settings.readingMode}
                  options={[
                    { value: 'scroll', label: 'Scroll' },
                    { value: 'paged', label: 'Pages' },
                  ]}
                  onChange={(readingMode) => applyChange({ readingMode })}
                />
              ),
            },
            {
              id: 'toolbar',
              label: 'Toolbar placement',
              keywords: 'toolbar top bottom hidden chrome',
              wide: true,
              control: (
                <ChoiceGroup
                  label="Toolbar placement"
                  value={settings.toolbar}
                  options={[
                    { value: 'top', label: 'Top' },
                    { value: 'bottom', label: 'Bottom' },
                    { value: 'hidden', label: 'Hidden' },
                  ]}
                  onChange={(toolbar) => applyChange({ toolbar })}
                />
              ),
            },
            {
              id: 'wpm',
              label: 'Reading speed',
              description: 'Words per minute used for the time-left estimate.',
              keywords: 'wpm words per minute speed estimate time left',
              control: (
                <RangeControl
                  label="Reading speed in words per minute"
                  value={settings.wpm}
                  min={100}
                  max={500}
                  step={10}
                  display={`${settings.wpm} wpm`}
                  onChange={(wpm) => applyChange({ wpm })}
                />
              ),
            },
          ],
        },
        {
          id: 'panes',
          title: 'Panes',
          settings: [
            {
              id: 'sync-scroll',
              label: 'Sync split scroll',
              description: 'Keep Summary and Original aligned in Split mode.',
              keywords: 'sync scroll split panes link',
              control: (
                <Toggle
                  label="Synchronize summary and original scrolling"
                  checked={settings.syncScroll}
                  onChange={(syncScroll) => applyChange({ syncScroll })}
                />
              ),
            },
            {
              id: 'swap-panes',
              label: 'Swap split panes',
              description: 'Show Original on the left and Summary on the right.',
              keywords: 'swap reverse panes order split',
              control: (
                <Toggle
                  label="Swap summary and original panes"
                  checked={settings.swapPanes}
                  onChange={(swapPanes) => applyChange({ swapPanes })}
                />
              ),
            },
          ],
        },
        {
          id: 'chrome',
          title: 'Chrome',
          settings: [
            {
              id: 'auto-hide',
              label: 'Auto-hide chrome',
              description: 'Hide toolbar and status bar after 3s of inactivity.',
              keywords: 'auto hide chrome immersive distraction free',
              control: (
                <Toggle
                  label="Auto hide toolbar on inactivity"
                  checked={settings.autoHideChrome}
                  onChange={(autoHideChrome) => applyChange({ autoHideChrome })}
                />
              ),
            },
            {
              id: 'tap-zones',
              label: 'Tap zones',
              description: 'Tap the left fifth to go back, the right fifth to go forward, the middle to toggle the toolbar.',
              keywords: 'tap zones click edges turn page',
              control: (
                <Toggle
                  label="E-reader tap zones"
                  checked={settings.tapZones}
                  onChange={(tapZones) => applyChange({ tapZones })}
                />
              ),
            },
          ],
        },
        {
          id: 'statusbar',
          title: 'Status bar',
          settings: [
            {
              id: 'status-chapter',
              label: 'Chapter title',
              keywords: 'status bar chapter title label',
              control: (
                <Toggle
                  label="Show the chapter title in the status bar"
                  checked={statusItems.chapterTitle}
                  onChange={(chapterTitle) =>
                    applyChange({ statusBarItems: { ...statusItems, chapterTitle } })
                  }
                />
              ),
            },
            {
              id: 'status-percent',
              label: 'Percent read',
              keywords: 'status bar percent progress percentage',
              control: (
                <Toggle
                  label="Show percent read in the status bar"
                  checked={statusItems.percentRead}
                  onChange={(percentRead) =>
                    applyChange({ statusBarItems: { ...statusItems, percentRead } })
                  }
                />
              ),
            },
            {
              id: 'status-time-left',
              label: 'Time left',
              keywords: 'status bar time left estimate remaining',
              control: (
                <Toggle
                  label="Show time left in the status bar"
                  checked={statusItems.timeLeft}
                  onChange={(timeLeft) =>
                    applyChange({ statusBarItems: { ...statusItems, timeLeft } })
                  }
                />
              ),
            },
          ],
        },
      ],
    },
    {
      ...TABS[3],
      sections: [
        {
          id: 'engine',
          title: 'Engine & voice',
          settings: [
            {
              id: 'tts-engine',
              label: 'Engine',
              keywords: 'tts engine system neural offline speech',
              wide: true,
              control: (
                <ChoiceGroup
                  label="Read-aloud engine"
                  value={settings.ttsEngine}
                  options={[
                    { value: 'system', label: 'System (offline)' },
                    ...(neuralAvailable
                      ? [{ value: 'neural' as const, label: 'Neural' }]
                      : []),
                  ]}
                  onChange={(ttsEngine) => applyChange({ ttsEngine })}
                />
              ),
            },
            settings.ttsEngine === 'system'
              ? {
                  id: 'tts-system-voice',
                  label: 'System voice',
                  keywords: 'voice speech narrator language',
                  wide: true,
                  control: (
                    <select
                      className="reader-settings__select"
                      value={settings.ttsVoiceURI ?? ''}
                      aria-label="System voice"
                      onChange={(e) => applyChange({ ttsVoiceURI: e.target.value || null })}
                    >
                      <option value="">(Default system voice)</option>
                      {voices.map((voice) => (
                        <option key={voice.uri} value={voice.uri}>
                          {voice.name} ({voice.lang})
                        </option>
                      ))}
                    </select>
                  ),
                }
              : {
                  id: 'tts-neural-voice',
                  label: 'Neural voice',
                  keywords: 'voice speech narrator locale',
                  wide: true,
                  control: (
                    <select
                      className="reader-settings__select"
                      value={settings.ttsNeuralVoice ?? ''}
                      aria-label="Neural voice"
                      onChange={(e) => applyChange({ ttsNeuralVoice: e.target.value || null })}
                    >
                      <option value="">(Default neural voice)</option>
                      {neuralVoices.map((voice) => (
                        <option key={voice.id} value={voice.id}>
                          {voice.name} ({voice.locale})
                        </option>
                      ))}
                    </select>
                  ),
                },
          ],
        },
        ...(settings.ttsEngine === 'neural'
          ? [
              {
                id: 'voice-packs',
                title: 'Offline voice packs',
                settings: [
                  {
                    id: 'voice-packs-list',
                    label: 'Voice packs',
                    description: 'Download a voice once to read aloud without a network.',
                    keywords: 'voice packs download offline model install',
                    wide: true,
                    control: (
                      <div className="reader-settings__packs">
                        {packsError && (
                          <span className="reader-settings__pack-note">
                            Voice pack info unavailable (sidecar offline).
                          </span>
                        )}
                        {packs.map((pack) => (
                          <div key={pack.id} className="reader-settings__pack">
                            <span className="reader-settings__pack-name">
                              {pack.name}
                              <span className="reader-settings__pack-meta">
                                {' '}
                                · {Math.round(pack.size_mb)} MB · {pack.license}
                              </span>
                            </span>
                            {pack.installed ? (
                              <button
                                type="button"
                                className="reader-settings__key-btn"
                                disabled={installingPack === pack.id}
                                onClick={() => handleRemovePack(pack)}
                              >
                                Remove
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="reader-settings__key-btn reader-settings__key-btn--primary"
                                disabled={installingPack !== null}
                                onClick={() => handleInstallPack(pack)}
                              >
                                {installingPack === pack.id ? 'Downloading…' : 'Install'}
                              </button>
                            )}
                          </div>
                        ))}
                        {installingPack !== null && (
                          <span className="reader-settings__pack-note" aria-live="polite">
                            Downloading voice pack… this can take a few minutes.
                          </span>
                        )}
                        {packMessage !== null && (
                          <span className="reader-settings__pack-note" role="status">
                            {packMessage}
                          </span>
                        )}
                      </div>
                    ),
                  },
                ],
              } satisfies SectionDef,
            ]
          : []),
        {
          id: 'playback',
          title: 'Playback',
          settings: [
            {
              id: 'tts-rate',
              label: 'Speed',
              keywords: 'rate speed playback slow fast',
              control: (
                <RangeControl
                  label="Speech playback rate"
                  value={settings.ttsRate}
                  min={0.5}
                  max={3}
                  step={0.1}
                  display={`${settings.ttsRate.toFixed(1)}×`}
                  onChange={(ttsRate) => applyChange({ ttsRate })}
                />
              ),
            },
            {
              id: 'tts-pitch',
              label: 'Pitch',
              keywords: 'pitch tone voice height',
              control: (
                <RangeControl
                  label="Voice pitch"
                  value={settings.ttsPitch}
                  min={0.5}
                  max={1.5}
                  step={0.1}
                  display={settings.ttsPitch.toFixed(1)}
                  onChange={(ttsPitch) => applyChange({ ttsPitch })}
                />
              ),
            },
            {
              id: 'tts-auto-advance',
              label: 'Auto-advance',
              description: 'Continue into the next chapter when the current one ends.',
              keywords: 'auto advance next chapter continue',
              control: (
                <Toggle
                  label="Advance chapter automatically when finished"
                  checked={settings.ttsAutoAdvance}
                  onChange={(ttsAutoAdvance) => applyChange({ ttsAutoAdvance })}
                />
              ),
            },
          ],
        },
      ],
    },
    {
      ...TABS[4],
      sections: [{ id: 'bindings', title: 'Bindings', settings: visibleShortcutRows }],
    },
  ];

  const query = searchQuery.trim().toLowerCase();
  const matchesQuery = (setting: SettingDef): boolean =>
    `${setting.label} ${setting.description ?? ''} ${setting.keywords ?? ''}`
      .toLowerCase()
      .includes(query);

  const searchMatches: Array<{ tab: TabDef; section: SectionDef; setting: SettingDef }> = [];
  if (query !== '') {
    for (const tabDef of tabDefs) {
      for (const section of tabDef.sections) {
        for (const setting of section.settings) {
          if (matchesQuery(setting)) searchMatches.push({ tab: tabDef, section, setting });
        }
      }
    }
  }

  const activeTab = tabDefs.find((entry) => entry.id === tab) ?? tabDefs[0];

  if (!open) return null;

  return (
    <div
      className="reader-settings-panel"
      data-reader-overlay="settings"
      role="dialog"
      aria-modal="true"
      aria-label="Reader settings"
    >
      <header className="reader-settings-panel__head">
        <div className="reader-settings-panel__title-row">
          <span className="reader-settings-panel__title">Reader Settings</span>

          <select
            className="reader-settings-panel__profiles"
            aria-label="Apply a reading profile"
            value=""
            onChange={(e) => {
              const profile = profiles.find((p) => p.id === e.target.value);
              if (profile) applyChange(profile.settings);
            }}
          >
            <option value="">Profiles…</option>
            {profiles.map((profile) => (
              <option key={profile.id} value={profile.id}>
                {profile.name}
                {profile.builtIn ? ' (built-in)' : ''}
              </option>
            ))}
          </select>

          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                className="reader-settings-panel__icon-btn"
                aria-label="Profile actions"
                title="Profile actions"
              >
                <MoreHorizontal size={16} aria-hidden="true" />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content
                className="reader-toolbar-v3__menu"
                sideOffset={6}
                align="end"
                aria-label="Reading profiles"
              >
                <DropdownMenu.Item
                  className="reader-toolbar-v3__menu-item"
                  onSelect={() => setProfileSaveOpen(true)}
                >
                  Save current as profile…
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="reader-toolbar-v3__menu-item"
                  onSelect={exportProfiles}
                >
                  Export profiles JSON
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="reader-toolbar-v3__menu-item"
                  onSelect={() => fileInputRef.current?.click()}
                >
                  Import profiles JSON
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>

          <input
            ref={fileInputRef}
            type="file"
            accept="application/json"
            style={{ display: 'none' }}
            aria-hidden="true"
            tabIndex={-1}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              void file.text().then((text) => {
                try {
                  const imported = importProfilesJson(text);
                  const merged = [...profiles, ...imported];
                  setProfiles(merged);
                  saveProfiles(merged);
                  setProfileImportError(null);
                } catch {
                  setProfileImportError('Invalid profile JSON file.');
                }
              });
            }}
          />

          {undoStack.length > 0 && (
            <button
              type="button"
              className="reader-settings-panel__icon-btn"
              aria-label="Undo last setting change"
              title="Undo last setting change (Ctrl+Z)"
              onClick={() => {
                const prev = undoStack[undoStack.length - 1];
                setUndoStack((s) => s.slice(0, -1));
                onChange(prev);
              }}
            >
              <Undo2 size={15} aria-hidden="true" />
            </button>
          )}

          <button
            type="button"
            className="reader-settings-panel__icon-btn"
            onClick={onClose}
            aria-label="Close settings"
            title="Close settings"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        {profileSaveOpen && (
          <div className="reader-settings-panel__profile-save">
            <input
              type="text"
              value={newProfileName}
              placeholder="New profile name"
              aria-label="New profile name"
              onChange={(e) => setNewProfileName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') saveCurrentProfile();
              }}
            />
            <button type="button" className="reader-settings__key-btn" onClick={saveCurrentProfile}>
              Save
            </button>
            <button
              type="button"
              className="reader-settings__key-btn reader-settings__key-btn--subtle"
              onClick={() => {
                setProfileSaveOpen(false);
                setNewProfileName('');
              }}
            >
              Cancel
            </button>
          </div>
        )}
        {profileImportError !== null && (
          <p className="reader-settings-panel__profile-error" role="alert">
            {profileImportError}
          </p>
        )}

        <div className="reader-settings-panel__search-row">
          <Search size={14} aria-hidden="true" className="reader-settings-panel__search-icon" />
          <input
            type="search"
            className="reader-settings-panel__search"
            placeholder="Search settings…"
            aria-label="Search reader settings"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
          {searchQuery !== '' && (
            <button
              type="button"
              className="reader-settings-panel__clear-search"
              aria-label="Clear settings search"
              onClick={() => setSearchQuery('')}
            >
              <X size={13} aria-hidden="true" />
            </button>
          )}
        </div>

        <div
          className="reader-settings-panel__tabs"
          role="tablist"
          aria-label="Settings sections"
        >
          {TABS.map((entry) => {
            const Icon = entry.icon;
            return (
              <button
                key={entry.id}
                type="button"
                role="tab"
                id={`reader-settings-tab-${entry.id}`}
                aria-selected={tab === entry.id}
                aria-controls={`reader-settings-panel-${entry.id}`}
                className={cx(
                  'reader-settings-panel__tab',
                  tab === entry.id && 'reader-settings-panel__tab--active',
                )}
                onClick={() => setTab(entry.id)}
              >
                <Icon size={14} aria-hidden="true" />
                <span className="reader-settings-panel__tab-label">{entry.label}</span>
              </button>
            );
          })}
        </div>
      </header>

      <div
        className="reader-settings-panel__body"
        id={`reader-settings-panel-${activeTab.id}`}
        role="tabpanel"
        aria-labelledby={`reader-settings-tab-${activeTab.id}`}
        tabIndex={0}
      >
        {query !== '' ? (
          <div className="reader-settings__results">
            {searchMatches.length === 0 ? (
              <div className="reader-settings__empty" role="status">
                <p>No settings match “{searchQuery.trim()}”.</p>
                <button
                  type="button"
                  className="reader-settings__key-btn"
                  onClick={() => setSearchQuery('')}
                >
                  Clear search
                </button>
              </div>
            ) : (
              TABS.map((entry) => {
                const group = searchMatches.filter((m) => m.tab.id === entry.id);
                if (group.length === 0) return null;
                return (
                  <section key={entry.id} className="reader-settings__section">
                    <h3 className="reader-settings__section-title">{entry.label}</h3>
                    {group.map(({ section, setting }) => (
                      <SettingRow
                        key={`${section.id}-${setting.id}`}
                        setting={{
                          ...setting,
                          description:
                            setting.description ?? `${entry.label} · ${section.title}`,
                        }}
                      />
                    ))}
                  </section>
                );
              })
            )}
          </div>
        ) : (
          <>
            {activeTab.id === 'keys' && (
              <div className="reader-settings__keys-toolbar">
                <input
                  type="search"
                  className="reader-settings-panel__search"
                  placeholder="Filter shortcuts…"
                  aria-label="Filter keyboard shortcuts"
                  value={shortcutFilter}
                  onChange={(e) => setShortcutFilter(e.target.value)}
                />
                <button
                  type="button"
                  className="reader-settings__key-btn"
                  onClick={() => applyChange({ shortcuts: { ...DEFAULT_SETTINGS.shortcuts } })}
                >
                  Reset to defaults
                </button>
              </div>
            )}

            {activeTab.id === 'keys' && conflictWarning && (
              <div className="reader-shortcut-conflict-banner" role="alert">
                <p>
                  <strong>Conflict:</strong> “{formatBinding(conflictWarning.binding)}” is already
                  assigned to <em>{READER_ACTION_LABELS[conflictWarning.conflictAction]}</em>.
                </p>
                <div className="reader-shortcut-conflict-actions">
                  <button
                    type="button"
                    className="reader-settings__key-btn reader-settings__key-btn--primary"
                    onClick={() => resolveConflict(true)}
                  >
                    Swap keys
                  </button>
                  <button
                    type="button"
                    className="reader-settings__key-btn"
                    onClick={() => resolveConflict(false)}
                  >
                    Overwrite
                  </button>
                  <button
                    type="button"
                    className="reader-settings__key-btn reader-settings__key-btn--subtle"
                    onClick={() => {
                      setConflictWarning(null);
                      setRecording(null);
                    }}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}

            {activeTab.sections.map((section) =>
              section.collapsible ? (
                <details key={section.id} className="reader-settings__details">
                  <summary className="reader-settings__details-summary">{section.title}</summary>
                  {section.settings.map((setting) => (
                    <SettingRow key={setting.id} setting={setting} />
                  ))}
                </details>
              ) : (
                <section key={section.id} className="reader-settings__section">
                  <h3 className="reader-settings__section-title">{section.title}</h3>
                  {section.settings.map((setting) => (
                    <SettingRow key={setting.id} setting={setting} />
                  ))}
                </section>
              ),
            )}

            {activeTab.id === 'keys' && (
              <div className="reader-settings__keys-footer">
                <button
                  type="button"
                  className="reader-settings__key-btn"
                  onClick={() => window.print()}
                >
                  <Printer size={13} aria-hidden="true" /> Print cheat sheet
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
