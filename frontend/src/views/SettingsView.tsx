import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  ContentMode,
  ExportFormat,
  ProviderPreset,
  ScraperAdaptersResponse,
  Setting,
  SummarizerDoctorReport,
  SummarizerDoctorResponse,
} from '../../../contracts/entities';
import { apiErrorMessage } from '../lib/api';
import * as dataService from '../lib/dataService';
import { changeLanguage } from '../i18n';
import { useUIStore } from '../lib/stores/uiStore';
import {
  DEFAULT_FORMAT_OPTIONS,
  parseFormatOptions,
  type ExportFormatOptions,
} from '../lib/exportFormats';
import { formatTimestamp } from '../lib/format';
import { SHORTCUT_GROUPS } from '../lib/shortcuts';
import type { SummarizerProviderConfig, SummarizerTiming } from '../mocks/settings';
import { Button } from '../components/Button';
import { Checkbox } from '../components/Checkbox';
import { ErrorState } from '../components/ErrorState';
import { ExportFormatEditor } from '../components/ExportFormatEditor';
import { Input } from '../components/Input';
import { LoadingSkeleton } from '../components/LoadingSkeleton';
import { ProviderHealthPanel } from '../components/ProviderHealthPanel';
import { BrowserSettingsSection } from '../components/BrowserSettingsSection';
import { BootTracePanel } from '../components/BootTracePanel';
import { SelfcheckSection } from '../components/SelfcheckSection';
import {
  AdvancedGroup,
  SettingsLayout,
  SETTINGS_CATEGORIES,
  type SettingsCategoryId,
} from '../components/settings/SettingsLayout';
import { JobsPerformanceSection } from '../components/settings/JobsPerformanceSection';
import { SidebarCustomizeSection } from '../components/settings/SidebarCustomizeSection';
import { PageHeader } from '../components/PageHeader';
import { pickFolder, SelectorRecorderWizard } from '../lib/trackABridge';
import { Select } from '../components/Select';
import { useToast } from '../components/Toast';
import { PromptPresetsPanel } from '../components/PromptPresetsPanel';
import { SummaryValidatorSection } from '../components/settings/SummaryValidatorSection';
import { ProviderPresetsPanel } from '../components/ProviderPresetsPanel';
import { BackupPanel } from '../components/BackupPanel';
import { CopyIcon, FolderOpenIcon, RefreshIcon } from '../components/icons';

const FORMAT_OPTIONS: Array<{ value: ExportFormat; label: string }> = [
  { value: 'EPUB', label: 'EPUB' },
  { value: 'PDF', label: 'PDF' },
  { value: 'TXT', label: 'TXT' },
  { value: 'MARKDOWN', label: 'Markdown' },
  { value: 'HTML', label: 'HTML (single file)' },
];

const CONTENT_MODE_OPTIONS: Array<{ value: ContentMode; label: string }> = [
  { value: 'SUMMARY', label: 'Summary' },
  { value: 'ORIGINAL', label: 'Original text' },
  { value: 'BOTH', label: 'Summary + Original' },
];

const THEME_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'dark', label: 'Dark' },
  { value: 'light', label: 'Light' },
  { value: 'sepia', label: 'Sepia (Warm parchment)' },
  { value: 'custom', label: 'Custom (Slate & teal)' },
];

const REDUCED_MOTION_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'system', label: 'System default' },
  { value: 'reduce', label: 'Reduced motion (minimal animations)' },
  { value: 'no-preference', label: 'Full motion (standard transitions)' },
];

const TIMING_FIELDS: Array<{ key: keyof SummarizerTiming; label: string; hint: string }> = [
  { key: 'min_interval_seconds', label: 'Min interval (s)', hint: 'Minimum seconds between AI calls' },
  { key: 'cooldown_calls', label: 'Cooldown calls', hint: 'Calls before a long cooldown' },
  { key: 'cooldown_seconds', label: 'Cooldown (s)', hint: 'Length of the long cooldown' },
  // "Daily quota" removed — the app is an unlimited-use case; the sidecar
  // never pauses on quota anymore. The inert key is still sent as 0 so the
  // provider-config validation (which requires the numeric key) keeps working.
  { key: 'response_stability_polls', label: 'Stability polls', hint: 'Polls before accepting a response' },
];

type ThemeChoice = 'dark' | 'light' | 'sepia' | 'custom';

interface TimingStrings {
  min_interval_seconds: string;
  cooldown_calls: string;
  cooldown_seconds: string;
  daily_quota: string;
  response_stability_polls: string;
}

/** Defaults mirroring contracts/summarizer-config.json for missing keys.
 *  daily_quota is inert (quota removed) and is written as 0 = unlimited. */
const DEFAULT_PROVIDER_NAME = 'user-custom-chat';
const DEFAULT_TIMING: SummarizerTiming = {
  min_interval_seconds: 20,
  cooldown_calls: 8,
  cooldown_seconds: 180,
  daily_quota: 0,
  response_stability_polls: 3,
};

const TIMING_KEYS = Object.keys(DEFAULT_TIMING) as Array<keyof SummarizerTiming>;

function timingToStrings(timing: SummarizerTiming): TimingStrings {
  return {
    min_interval_seconds: String(timing.min_interval_seconds),
    cooldown_calls: String(timing.cooldown_calls),
    cooldown_seconds: String(timing.cooldown_seconds),
    daily_quota: String(timing.daily_quota),
    response_stability_polls: String(timing.response_stability_polls),
  };
}

function parseTiming(strings: TimingStrings): SummarizerTiming | null {
  const parsed: Record<string, number> = {};
  for (const [key, raw] of Object.entries(strings)) {
    const value = Number.parseInt(raw, 10);
    if (Number.isNaN(value) || value < 0) return null;
    parsed[key] = value;
  }
  return {
    min_interval_seconds: parsed.min_interval_seconds,
    cooldown_calls: parsed.cooldown_calls,
    cooldown_seconds: parsed.cooldown_seconds,
    daily_quota: 0, // quota removed — always written as unlimited
    response_stability_polls: parsed.response_stability_polls,
  };
}

function settingValue(settings: Setting[], key: string): string | undefined {
  return settings.find((s) => s.key === key)?.value;
}

/** Lenient provider-row parse: null-shaped values become form defaults. */
function parseProviderRow(value: string | undefined): Partial<SummarizerProviderConfig> | null {
  if (value === undefined) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
    return parsed as Partial<SummarizerProviderConfig>;
  } catch {
    return null;
  }
}

/** Parse a JSON-encoded string and keep it only when it is an allowed value. */
function parseJsonEnum(value: string | undefined, allowed: string[]): string | null {
  if (value === undefined) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    return typeof parsed === 'string' && allowed.includes(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** Parse any JSON-encoded string value (null for non-strings/corrupt rows). */
function parseJsonString(value: string | undefined): string | null {
  if (value === undefined) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    return typeof parsed === 'string' ? parsed : null;
  } catch {
    return null;
  }
}

const NEW_CHAT_MAX = 10;
const NEW_CHAT_DEFAULT = '5';

function parseNewChatEveryN(value: string | undefined): string {
  if (value === undefined) return NEW_CHAT_DEFAULT;
  try {
    const parsed: unknown = JSON.parse(value);
    if (typeof parsed !== 'number' || !Number.isInteger(parsed)) return NEW_CHAT_DEFAULT;
    if (parsed < 1) return '1';
    if (parsed > NEW_CHAT_MAX) return String(NEW_CHAT_MAX);
    return String(parsed);
  } catch {
    return NEW_CHAT_DEFAULT;
  }
}

function parseFailoverOrder(value: string | undefined): string[] {
  if (value === undefined) return [];
  try {
    const parsed: unknown = JSON.parse(value);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is string => typeof item === 'string' && item.trim() !== '');
  } catch {
    return [];
  }
}

/** Parse a JSON-encoded boolean (null when absent or not a boolean). */
function parseJsonBool(value: string | undefined): boolean | null {
  if (value === undefined) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    return typeof parsed === 'boolean' ? parsed : null;
  } catch {
    return null;
  }
}

/** Parallel summarization lanes: JSON int 1–50 (default 3, matching sidecar). */
const DEFAULT_PARALLEL_LANES = 3;
const MIN_PARALLEL_LANES = 1;
const MAX_PARALLEL_LANES = 50;

function clampParallelLanes(n: number): number {
  if (!Number.isFinite(n)) return DEFAULT_PARALLEL_LANES;
  return Math.min(MAX_PARALLEL_LANES, Math.max(MIN_PARALLEL_LANES, Math.round(n)));
}

function parseParallelLanes(
  value: string | undefined,
  fallbackTabs?: string | undefined,
): number {
  const tryParse = (raw: string | undefined): number | null => {
    if (raw === undefined) return null;
    try {
      const parsed: unknown = JSON.parse(raw);
      if (typeof parsed === 'number' && Number.isFinite(parsed) && parsed >= MIN_PARALLEL_LANES) {
        return clampParallelLanes(parsed);
      }
      if (typeof parsed === 'string' && parsed.trim() !== '') {
        const num = Number(parsed);
        if (Number.isFinite(num) && num >= MIN_PARALLEL_LANES) {
          return clampParallelLanes(num);
        }
      }
    } catch {
      const num = Number(raw);
      if (Number.isFinite(num) && num >= MIN_PARALLEL_LANES) {
        return clampParallelLanes(num);
      }
    }
    return null;
  };

  return tryParse(value) ?? tryParse(fallbackTabs) ?? DEFAULT_PARALLEL_LANES;
}

/**
 * ui.notifications is a JSON boolean; anything other than a parsed `false`
 * counts as enabled (absent = enabled, matching the backend semantics).
 */
function parseNotificationsEnabled(value: string | undefined): boolean {
  if (value === undefined) return true;
  try {
    const parsed: unknown = JSON.parse(value);
    return parsed !== false;
  } catch {
    return true;
  }
}

/**
 * Shared selectors-text sanity parse for Save and Validate: must be a JSON
 * object of string -> string. Throws with a human-readable message.
 */
function parseSelectorsText(text: string): Record<string, string> {
  const parsed: unknown = JSON.parse(text);
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('must be a JSON object');
  }
  const entries = Object.entries(parsed as Record<string, unknown>);
  const nonString = entries.find(([, value]) => typeof value !== 'string');
  if (nonString !== undefined) {
    throw new Error(`selector "${nonString[0]}" must be a string`);
  }
  return Object.fromEntries(entries.map(([key, value]) => [key, String(value)]));
}

/**
 * Settings form bound to the live settings table. Values are JSON-encoded
 * strings; the server allowlist accepts exactly "summarizer.provider",
 * "export.default_format", "export.default_content_mode", "ui.theme" and
 * "ui.notifications" (Phase 2-B, saved immediately on toggle instead of via
 * "Save settings").
 * Save is sequential (provider → exports → theme) and aborts on the first
 * server 422, whose detail is surfaced verbatim via toast.
 */
export interface SettingsViewProps {
  initialCategory?: SettingsCategoryId;
}

export function SettingsView({ initialCategory = 'library' }: SettingsViewProps = {}) {
  const { toast } = useToast();
  const contentWidth = useUIStore((s) => s.contentWidth);
  const setContentWidth = useUIStore((s) => s.setContentWidth);
  const onLaunch = useUIStore((s) => s.onLaunch);
  const setOnLaunch = useUIStore((s) => s.setOnLaunch);
  const [activeCategory, setActiveCategory] = useState<SettingsCategoryId>(() => {
    if (typeof window !== 'undefined') {
      const m = window.location.hash.match(/^#settings\/([a-z-]+)$/i);
      if (m && SETTINGS_CATEGORIES.some((c) => c.id === m[1])) {
        return m[1] as SettingsCategoryId;
      }
    }
    return initialCategory;
  });

  const handleSelectCategory = (id: SettingsCategoryId) => {
    setActiveCategory(id);
    if (typeof window !== 'undefined') {
      window.history.replaceState(null, '', `#settings/${id}`);
    }
  };
  const [searchQuery, setSearchQuery] = useState('');
  const [modifiedOnly, setModifiedOnly] = useState(false);
  const [parallelLanes, setParallelLanes] = useState(DEFAULT_PARALLEL_LANES);
  const lanesDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingLanesRef = useRef<number | null>(null);
  const lanesSaveSeqRef = useRef(0);
  const [settings, setSettings] = useState<Setting[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [updateStatus, setUpdateStatus] = useState<string | null>(null);

  // Provider form state
  const [providerName, setProviderName] = useState(DEFAULT_PROVIDER_NAME);
  const [providerUrl, setProviderUrl] = useState('');
  const [selectorsText, setSelectorsText] = useState('{}');
  const [selectorsError, setSelectorsError] = useState<string | null>(null);
  const [providerNotice, setProviderNotice] = useState<string | null>(null);
  // Provider-row keys the form does not edit (id, strategies, profile_dir…).
  // Captured on load and merged back on save — dropping "id" used to break
  // per-provider prompt-preset mappings after any Settings save.
  const [providerExtra, setProviderExtra] = useState<Record<string, unknown>>({});
  const [timing, setTiming] = useState<TimingStrings>(timingToStrings(DEFAULT_TIMING));
  // Export defaults
  const [exportFormat, setExportFormat] = useState<ExportFormat>('EPUB');
  const [contentMode, setContentMode] = useState<ContentMode>('SUMMARY');
  // Chat hygiene + multi-provider failover (Phase 2).
  const [newChatEveryN, setNewChatEveryN] = useState(NEW_CHAT_DEFAULT);
  const [failoverEnabled, setFailoverEnabled] = useState(false);
  const [failoverOrder, setFailoverOrder] = useState<string[]>([]);
  const [availablePresets, setAvailablePresets] = useState<ProviderPreset[]>([]);
  const [healthRefreshKey, setHealthRefreshKey] = useState(0);
  const [acceptingSelectors, setAcceptingSelectors] = useState(false);
  // Export location (export.directory; "" = the default data-dir/exports).
  const [exportDir, setExportDir] = useState('');
  const [systemPaths, setSystemPaths] = useState<{
    default_export_dir: string;
    export_dir: string;
    logs_dir?: string;
    profiles_dir?: string;
    is_custom: boolean;
  } | null>(null);
  // Per-format export document composition (export.format_options).
  const [formatOptions, setFormatOptions] = useState<ExportFormatOptions>(() =>
    structuredClone(DEFAULT_FORMAT_OPTIONS),
  );
  // Theme (stored as ui.theme)
  const [themeChoice, setThemeChoice] = useState<ThemeChoice>('dark');
  const [language, setLanguage] = useState<string>(() => {
    try { return window.localStorage.getItem('ns.language') || 'en'; } catch { return 'en'; }
  });
  const [reducedMotion, setReducedMotion] = useState<string>(() => {
    try { return window.localStorage.getItem('ns.reduced-motion') || 'system'; } catch { return 'system'; }
  });
  const [savedTheme, setSavedTheme] = useState<ThemeChoice | null>(null);
  // Desktop notifications (stored as ui.notifications — saved on toggle)
  const [notificationsEnabled, setNotificationsEnabled] = useState(true);
  // Reader v4 startup behaviour (saved immediately, like notifications).
  const [openReaderOnLaunch, setOpenReaderOnLaunch] = useState(true);
  const [readerDockLayout, setReaderDockLayout] = useState(false);
  // Scraper v2: check for new chapters on launch + loaded adapters info.
  const [checkOnLaunch, setCheckOnLaunch] = useState(false);
  const [adaptersInfo, setAdaptersInfo] = useState<ScraperAdaptersResponse | null>(null);

  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [doctor, setDoctor] = useState<SummarizerDoctorResponse | null>(null);
  const [doctorError, setDoctorError] = useState<string | null>(null);
  // Selector Validate (server-side PUT, saves on success)
  const [validating, setValidating] = useState(false);
  const [validateStatus, setValidateStatus] = useState<'ok' | null>(null);
  // Selector doctor (SLOW browser probe — never wire this to Test Connection)
  const [runningDoctor, setRunningDoctor] = useState(false);
  const [selectorDoctor, setSelectorDoctor] = useState<SummarizerDoctorReport | null>(null);
  const [selectorDoctorError, setSelectorDoctorError] = useState<string | null>(null);

  /** Map raw settings rows into the form state (defensive; defaults on gaps). */
  function applySettings(rows: Setting[]) {
    const providerRow = settingValue(rows, 'summarizer.provider');
    const provider = parseProviderRow(providerRow);
    if (provider === null && providerRow !== undefined) {
      setProviderNotice('The summarizer.provider value is malformed — showing defaults.');
    } else if (providerRow === undefined) {
      setProviderNotice('The summarizer.provider setting is missing — showing defaults.');
    } else {
      setProviderNotice(null);
    }

    const rawProvider = provider as unknown as Record<string, unknown> | null;
    const extra: Record<string, unknown> = {};
    if (rawProvider !== null) {
      for (const [key, value] of Object.entries(rawProvider)) {
        if (key !== 'name' && key !== 'url' && key !== 'selectors' && key !== 'timing') {
          extra[key] = value;
        }
      }
    }
    setProviderExtra(extra);

    setProviderName(
      typeof provider?.name === 'string' && provider.name !== ''
        ? provider.name
        : DEFAULT_PROVIDER_NAME,
    );
    setProviderUrl(typeof provider?.url === 'string' ? provider.url : '');
    setSelectorsText(
      provider?.selectors !== null &&
        typeof provider?.selectors === 'object' &&
        provider?.selectors !== undefined
        ? JSON.stringify(provider.selectors, null, 2)
        : '{}',
    );
    const timing: SummarizerTiming = { ...DEFAULT_TIMING };
    if (provider?.timing !== null && typeof provider?.timing === 'object' && provider?.timing !== undefined) {
      const rawTiming = provider.timing as unknown as Record<string, unknown>;
      for (const key of TIMING_KEYS) {
        const value = rawTiming[key];
        if (typeof value === 'number' && Number.isFinite(value) && value >= 0) {
          timing[key] = value;
        }
      }
    }
    setTiming(timingToStrings(timing));

    const format = parseJsonEnum(settingValue(rows, 'export.default_format'), [
      'EPUB',
      'PDF',
      'TXT',
      'MARKDOWN',
      'HTML',
    ]);
    if (format !== null) setExportFormat(format as ExportFormat);
    const mode = parseJsonEnum(settingValue(rows, 'export.default_content_mode'), [
      'SUMMARY',
      'ORIGINAL',
      'BOTH',
    ]);
    if (mode !== null) setContentMode(mode as ContentMode);
    // Single source of truth: summarizer.parallel_lanes. The legacy
    // summarizer.parallel_tabs value is only consulted as a one-time display
    // fallback when migrating old installs (see the load effect).
    setParallelLanes(
      parseParallelLanes(
        settingValue(rows, 'summarizer.parallel_lanes'),
        settingValue(rows, 'summarizer.parallel_tabs'),
      ),
    );
    setNewChatEveryN(parseNewChatEveryN(settingValue(rows, 'summarizer.new_chat_every_n')));
    setFailoverEnabled(parseJsonBool(settingValue(rows, 'summarizer.failover_enabled')) ?? false);
    setFailoverOrder(parseFailoverOrder(settingValue(rows, 'summarizer.failover_order')));
    setExportDir(parseJsonString(settingValue(rows, 'export.directory')) ?? '');
    setFormatOptions(parseFormatOptions(settingValue(rows, 'export.format_options')));
    const theme = parseJsonEnum(settingValue(rows, 'ui.theme'), ['dark', 'light', 'sepia', 'custom']);
    setSavedTheme(theme as ThemeChoice | null);
    setThemeChoice((theme as ThemeChoice) || 'dark');
    setNotificationsEnabled(parseNotificationsEnabled(settingValue(rows, 'ui.notifications')));
    setOpenReaderOnLaunch(
      parseJsonBool(settingValue(rows, 'ui.openReaderOnLaunch')) ?? true,
    );
    setReaderDockLayout(
      parseJsonString(settingValue(rows, 'ui.readerDefaultLayout')) === 'dock',
    );
    setCheckOnLaunch(
      parseJsonBool(settingValue(rows, 'scraper.check_on_launch')) ?? false,
    );
  }

  const flushParallelLanes = useCallback(
    async (valueToSave: number) => {
      const seq = ++lanesSaveSeqRef.current;
      try {
        await dataService.updateSetting({
          key: 'summarizer.parallel_lanes',
          value: JSON.stringify(valueToSave),
        });
      } catch (err: unknown) {
        if (seq === lanesSaveSeqRef.current) {
          toast({
            variant: 'error',
            title: 'Could not save parallel lanes',
            description: apiErrorMessage(err),
          });
        }
      }
    },
    [toast],
  );

  const handleParallelLanesChange = useCallback(
    (next: number, immediate = false) => {
      const clamped = clampParallelLanes(next);
      setParallelLanes(clamped);

      if (lanesDebounceRef.current !== null) {
        clearTimeout(lanesDebounceRef.current);
        lanesDebounceRef.current = null;
      }

      if (immediate) {
        pendingLanesRef.current = null;
        void flushParallelLanes(clamped);
        return;
      }

      pendingLanesRef.current = clamped;
      lanesDebounceRef.current = setTimeout(() => {
        lanesDebounceRef.current = null;
        const val = pendingLanesRef.current;
        pendingLanesRef.current = null;
        if (val !== null) {
          void flushParallelLanes(val);
        }
      }, 350);
    },
    [flushParallelLanes],
  );

  useEffect(() => {
    const flushPending = () => {
      if (lanesDebounceRef.current !== null) {
        clearTimeout(lanesDebounceRef.current);
        lanesDebounceRef.current = null;
      }
      const val = pendingLanesRef.current;
      if (val !== null) {
        pendingLanesRef.current = null;
        void flushParallelLanes(val);
      }
    };

    window.addEventListener('beforeunload', flushPending);
    return () => {
      window.removeEventListener('beforeunload', flushPending);
      flushPending();
    };
  }, [flushParallelLanes]);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    dataService
      .getSettings()
      .then((res) => {
        if (cancelled) return;
        setSettings(res.settings);
        applySettings(res.settings);
        // One-time migration: old installs only have the legacy
        // summarizer.parallel_tabs key. Adopt its value into the single
        // source of truth (summarizer.parallel_lanes) so no one silently
        // drops back to the default. Never writes the legacy key again.
        const hasLanes = res.settings.some((s) => s.key === 'summarizer.parallel_lanes');
        const legacyTabs = res.settings.find((s) => s.key === 'summarizer.parallel_tabs');
        if (!hasLanes && legacyTabs) {
          void flushParallelLanes(parseParallelLanes(undefined, legacyTabs.value));
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(apiErrorMessage(err));
      });
    // Best-effort: the resolved export locations (Settings → Export location
    // display). Degrades to hidden when the sidecar is unavailable.
    dataService
      .getSystemPaths()
      .then((paths) => {
        if (!cancelled) setSystemPaths(paths);
      })
      .catch(() => {
        if (!cancelled) setSystemPaths(null);
      });
    if (typeof dataService.listScraperAdapters === 'function') {
      dataService
        .listScraperAdapters()
        .then((res) => {
          if (!cancelled) setAdaptersInfo(res);
        })
        .catch(() => {
          if (!cancelled) setAdaptersInfo(null);
        });
    }
    return () => {
      cancelled = true;
    };
  }, [reloadNonce, flushParallelLanes]);

  /**
   * Build the provider payload shared by Save and Validate. On client-side
   * problems (selectors JSON, timing numbers) it surfaces the error itself
   * and returns null so callers skip the server round-trip.
   */
  function buildProviderPayload(): (SummarizerProviderConfig & Record<string, unknown>) | null {
    // Validate selectors JSON (object of string -> string).
    let selectors: Record<string, string>;
    try {
      selectors = parseSelectorsText(selectorsText);
    } catch (err: unknown) {
      setSelectorsError(
        `Invalid JSON: ${err instanceof Error ? err.message : 'could not parse'}`,
      );
      return null;
    }
    setSelectorsError(null);

    // Validate timing numbers.
    const timingNumbers = parseTiming(timing);
    if (!timingNumbers) {
      toast({
        variant: 'error',
        title: 'Timing values must be non-negative whole numbers',
      });
      return null;
    }

    // Rebuild the full provider config from the form fields, preserving the
    // keys the form does not edit (id/strategies/profile_dir captured on
    // load) — the sidecar's per-provider prompt mappings key off "id".
    const trimmedName = providerName.trim();
    return {
      ...providerExtra,
      name: trimmedName === '' ? DEFAULT_PROVIDER_NAME : trimmedName,
      url: providerUrl.trim(),
      selectors,
      timing: timingNumbers,
    };
  }

  async function handleSave() {
    if (!settings) return;

    const providerPayload = buildProviderPayload();
    if (providerPayload === null) return;

    setSaving(true);
    try {
      // Sequential per-key PUTs; abort on the first server error.
      await dataService.updateSetting({
        key: 'summarizer.provider',
        value: JSON.stringify(providerPayload, null, 2),
      });
      await dataService.updateSetting({
        key: 'export.default_format',
        value: JSON.stringify(exportFormat),
      });
      await dataService.updateSetting({
        key: 'export.default_content_mode',
        value: JSON.stringify(contentMode),
      });
      await dataService.updateSetting({
        key: 'summarizer.new_chat_every_n',
        value: JSON.stringify(
          Math.min(NEW_CHAT_MAX, Math.max(1, Number.parseInt(newChatEveryN, 10) || 5)),
        ),
      });
      await dataService.updateSetting({
        key: 'summarizer.failover_enabled',
        value: JSON.stringify(failoverEnabled),
      });
      await dataService.updateSetting({
        key: 'summarizer.failover_order',
        value: JSON.stringify(failoverOrder),
      });
      await dataService.updateSetting({
        key: 'export.directory',
        value: JSON.stringify(exportDir.trim()),
      });
      await dataService.updateSetting({
        key: 'export.format_options',
        value: JSON.stringify(formatOptions),
      });
      if (savedTheme === null || savedTheme !== themeChoice) {
        await dataService.updateSetting({
          key: 'ui.theme',
          value: JSON.stringify(themeChoice),
        });
      }
      toast({ variant: 'success', title: 'Settings saved' });

      // Re-fetch to confirm the persisted state and re-sync the form.
      try {
        const res = await dataService.getSettings();
        setSettings(res.settings);
        applySettings(res.settings);
      } catch (err: unknown) {
        toast({
          variant: 'warning',
          title: 'Saved, but the confirmation fetch failed',
          description: apiErrorMessage(err),
        });
      }
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not save settings',
        description: apiErrorMessage(err),
      });
    } finally {
      setSaving(false);
    }
  }

  async function handleTestConnection() {
    setTesting(true);
    setDoctor(null);
    setDoctorError(null);
    try {
      const report = await dataService.getSummarizerDoctor();
      setDoctor(report);
    } catch (err: unknown) {
      setDoctorError(apiErrorMessage(err));
    } finally {
      setTesting(false);
    }
  }

  /**
   * Notifications persist immediately on toggle (not via "Save settings"),
   * mirroring the sidebar theme toggle's instant-apply behavior; failures
   * revert the checkbox and surface the server detail via toast.
   */
  async function handleNotificationsToggle(enabled: boolean) {
    const previous = notificationsEnabled;
    setNotificationsEnabled(enabled);
    try {
      await dataService.updateSetting({
        key: 'ui.notifications',
        value: JSON.stringify(enabled),
      });
      toast({
        variant: 'success',
        title: enabled ? 'Desktop notifications on' : 'Desktop notifications off',
      });
    } catch (err: unknown) {
      setNotificationsEnabled(previous); // revert the optimistic toggle
      toast({
        variant: 'error',
        title: 'Could not save the notifications setting',
        description: apiErrorMessage(err),
      });
    }
  }

  /** Startup preferences: optimistic, reverted when the PUT is rejected. */
  async function handleStartupSetting(
    key: 'ui.openReaderOnLaunch' | 'ui.readerDefaultLayout' | 'scraper.check_on_launch',
    value: unknown,
  ) {
    try {
      await dataService.updateSetting({ key, value: JSON.stringify(value) });
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not save the startup setting',
        description: apiErrorMessage(err),
      });
      setReloadNonce((n) => n + 1); // re-sync from the server
    }
  }

  async function handleValidateSelectors() {
    const providerPayload = buildProviderPayload();
    if (providerPayload === null) return; // client-side error already shown

    setValidating(true);
    setValidateStatus(null);
    try {
      // The server-side PUT validates and saves in one step, so a valid
      // validate persists the provider config too.
      await dataService.updateSetting({
        key: 'summarizer.provider',
        value: JSON.stringify(providerPayload, null, 2),
      });
      setValidateStatus('ok');
    } catch (err: unknown) {
      // The server detail (e.g. a 422 on an unknown selector key) is the
      // authoritative diagnosis — show it verbatim at the textarea.
      setSelectorsError(apiErrorMessage(err));
    } finally {
      setValidating(false);
    }
  }

  async function handleRunDoctor(liveTest = false) {
    setRunningDoctor(true);
    setSelectorDoctor(null);
    setSelectorDoctorError(null);
    try {
      const report = await dataService.getSelectorDoctor(liveTest);
      setSelectorDoctor(report);
      setHealthRefreshKey((k) => k + 1);
    } catch (err: unknown) {
      setSelectorDoctorError(apiErrorMessage(err));
    } finally {
      setRunningDoctor(false);
    }
  }

  async function handleAcceptSelectors(selectors: Record<string, string>, markVerified: boolean) {
    if (acceptingSelectors || Object.keys(selectors).length === 0) return;
    setAcceptingSelectors(true);
    try {
      await dataService.acceptDoctorSelectors({
        selectors,
        mark_verified: markVerified,
      });
      toast({
        variant: 'success',
        title: 'Proposed selectors saved',
        description: `${Object.keys(selectors).length} selector(s) applied to the active provider.`,
      });
      setReloadNonce((n) => n + 1);
      setHealthRefreshKey((k) => k + 1);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not apply proposed selectors',
        description: apiErrorMessage(err),
      });
    } finally {
      setAcceptingSelectors(false);
    }
  }

  function toggleFailoverProvider(id: string) {
    setFailoverOrder((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]));
  }

  function moveFailoverProvider(index: number, delta: -1 | 1) {
    setFailoverOrder((prev) => {
      const nextIndex = index + delta;
      if (nextIndex < 0 || nextIndex >= prev.length) return prev;
      const copy = [...prev];
      const [moved] = copy.splice(index, 1);
      copy.splice(nextIndex, 0, moved);
      return copy;
    });
  }

  if (!settings && !error) {
    return (
      <div className="page">
        <h1 className="page__title">Settings</h1>
        <LoadingSkeleton variant="form" lines={8} />
      </div>
    );
  }

  if (error) {
    return (
      <div className="page">
        <h1 className="page__title">Settings</h1>
        <ErrorState message={error} onRetry={() => setReloadNonce((n) => n + 1)} />
      </div>
    );
  }

  const activeMeta = SETTINGS_CATEGORIES.find((c) => c.id === activeCategory);

  return (
    <div className="page">
      <PageHeader
        title="Settings"
        subtitle={activeMeta?.description}
      />
      <SettingsLayout
        activeCategory={activeCategory}
        onSelectCategory={handleSelectCategory}
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
        modifiedOnly={modifiedOnly}
        onToggleModifiedOnly={() => setModifiedOnly((v) => !v)}
      >
      <div className="settings">
        {activeCategory === 'library' && (
          <div className="settings-section-stack">
            <section className="card settings-card">
              <h2 className="settings-card__title">Display &amp; Launch</h2>
              <div className="settings__grid">
                <Select
                  label="Content width"
                  value={contentWidth}
                  onValueChange={(v) => setContentWidth(v as 'fit' | 'comfortable' | 'wide')}
                  options={[
                    { value: 'fit', label: 'Fit window (default)' },
                    { value: 'wide', label: 'Wide (1600px)' },
                    { value: 'comfortable', label: 'Comfortable (1200px)' },
                  ]}
                />
                <Select
                  label="On launch"
                  value={onLaunch}
                  onValueChange={(v) => setOnLaunch(v as 'library' | 'resume')}
                  options={[
                    { value: 'library', label: 'Show library' },
                    { value: 'resume', label: 'Resume reading' },
                  ]}
                />
              </div>
            </section>
            <SidebarCustomizeSection />
          </div>
        )}
        {activeCategory === 'jobs' && (
          <JobsPerformanceSection
            parallelLanes={parallelLanes}
            onChangeParallelLanes={handleParallelLanesChange}
            onResetParallelLanes={() => handleParallelLanesChange(DEFAULT_PARALLEL_LANES, true)}
          />
        )}
        {activeCategory === 'providers' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Summarizer provider</h2>
          <SelectorRecorderWizard
            providerId={providerName}
            onSaved={() => setReloadNonce((n) => n + 1)}
          />
          <ProviderPresetsPanel
            onApplied={() => setReloadNonce((n) => n + 1)}
            onPresetsLoaded={setAvailablePresets}
          />
          {systemPaths?.profiles_dir && (
            <p className="field__hint">
              Editable provider JSON profiles live in <code>{systemPaths.profiles_dir}</code>.
              <Button
                size="sm"
                variant="ghost"
                onClick={() => void pickFolder(systemPaths.export_dir)}
              >
                Browse export folder
              </Button>
            </p>
          )}
          {providerNotice && <p className="settings__notice" role="status">{providerNotice}</p>}
          <div className="field-row">
            <Input
              label="Name"
              value={providerName}
              onChange={(e) => setProviderName(e.target.value)}
            />
            <Input
              label="Provider URL"
              type="url"
              placeholder="https://user-ai-site.example.com"
              value={providerUrl}
              onChange={(e) => setProviderUrl(e.target.value)}
            />
          </div>
          <AdvancedGroup title="Advanced: Selectors JSON">
          <div className="field">
            <label className="field__label" htmlFor="selectors-json">
              Selectors (JSON)
            </label>
            <textarea
              id="selectors-json"
              className={`field__textarea${selectorsError ? ' field__textarea--invalid' : ''}`}
              rows={10}
              spellCheck={false}
              value={selectorsText}
              onChange={(e) => {
                setSelectorsText(e.target.value);
                setValidateStatus(null);
              }}
              aria-invalid={selectorsError ? true : undefined}
            />
            {selectorsError ? (
              <span className="field__error" role="alert">
                {selectorsError}
              </span>
            ) : (
              <span className="field__hint">
                CSS selectors the sidecar uses to drive the chat site: <code>input</code>,{' '}
                <code>send_button</code>, <code>response_container</code>,{' '}
                <code>limit_regions</code> (where limit banners live; empty = safe defaults), and{' '}
                <code>message_container</code> (user + assistant message containers, excluded from
                wall scans).
              </span>
            )}
            <div className="settings__inline-actions">
              <Button
                variant="secondary"
                disabled={validating}
                onClick={() => void handleValidateSelectors()}
              >
                {validating ? 'Validating…' : 'Validate'}
              </Button>
              <span className="field__hint">
                Sends the provider config to the server for validation — a valid config is saved
                too.
              </span>
            </div>
            {validateStatus === 'ok' && (
              <span className="settings__valid-status" role="status">
                Provider settings are valid — saved.
              </span>
            )}
          </div>
          </AdvancedGroup>
          <div className="settings__inline-actions">
            <Button
              variant="secondary"
              disabled={testing}
              onClick={() => void handleTestConnection()}
            >
              {testing ? 'Testing…' : 'Test Connection'}
            </Button>
            <Button
              variant="secondary"
              disabled={runningDoctor}
              onClick={() => void handleRunDoctor(false)}
            >
              {runningDoctor ? 'Running doctor…' : 'Run selector doctor'}
            </Button>
            <Button
              variant="primary"
              disabled={runningDoctor}
              onClick={() => void handleRunDoctor(true)}
            >
              {runningDoctor ? 'Running Doctor v2…' : 'Run Doctor v2 (live test)'}
            </Button>
          </div>
          <span className="field__hint">
            "Run selector doctor" checks page DOM and proposes replacement selectors. "Run Doctor v2
            (live test)" also sends a tiny "Reply with OK" prompt end-to-end.
          </span>
          {doctor && (
            <div className={`doctor${doctor.ok ? '' : ' doctor--fail'}`} role="status">
              <div className="doctor__overall">
                <span
                  className={`doctor__dot ${doctor.ok ? 'doctor__dot--ok' : 'doctor__dot--fail'}`}
                  aria-hidden
                />
                <span>{doctor.ok ? 'Provider looks ready' : 'Provider check found problems'}</span>
                {doctor.url && <span className="doctor__url muted">{doctor.url}</span>}
                <span className="doctor__checked muted">
                  checked {formatTimestamp(doctor.checked_at)}
                </span>
              </div>
              <ul className="doctor__list">
                {doctor.checks.map((check) => (
                  <li key={check.name} className="doctor__item">
                    <span
                      className={`doctor__dot ${check.ok ? 'doctor__dot--ok' : 'doctor__dot--fail'}`}
                      aria-hidden
                    />
                    <span className="doctor__name">{check.name}</span>
                    <span className="doctor__detail">{check.detail}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {doctorError && (
            <span className="field__error" role="alert">
              {doctorError}
            </span>
          )}
          {selectorDoctor && (
            <div
              className={`doctor${selectorDoctor.status === 'ready' ? '' : ' doctor--fail'}`}
              role="status"
            >
              <div className="doctor__overall">
                <span
                  className={`doctor__dot ${
                    selectorDoctor.status === 'ready' ? 'doctor__dot--ok' : 'doctor__dot--fail'
                  }`}
                  aria-hidden
                />
                <span>Selector doctor — {selectorDoctor.status}</span>
                {selectorDoctor.url && <span className="doctor__url muted">{selectorDoctor.url}</span>}
                {typeof selectorDoctor.response_ms === 'number' && (
                  <span className="muted">({selectorDoctor.response_ms} ms)</span>
                )}
              </div>
              <span className="doctor__message">{selectorDoctor.message}</span>
              {selectorDoctor.mini_reply && (
                <p className="field__hint">
                  Live test reply: <code>{selectorDoctor.mini_reply}</code>
                </p>
              )}

              {selectorDoctor.stages && selectorDoctor.stages.length > 0 && (
                <ul className="doctor__stages">
                  {selectorDoctor.stages.map((stage) => (
                    <li key={stage.name} className="doctor__stage">
                      <span
                        className={`doctor__dot ${
                          stage.status === 'pass'
                            ? 'doctor__dot--ok'
                            : stage.status === 'fail'
                              ? 'doctor__dot--fail'
                              : ''
                        }`}
                        aria-hidden
                      />
                      <span className="doctor__name">{stage.name}</span>
                      <span className="doctor__detail">{stage.detail}</span>
                      {stage.suggested_fix && (
                        <span className="doctor__fix muted">Fix: {stage.suggested_fix}</span>
                      )}
                    </li>
                  ))}
                </ul>
              )}

              {selectorDoctor.proposed_selectors &&
                Object.keys(selectorDoctor.proposed_selectors).length > 0 && (
                  <div className="doctor__candidates">
                    <div className="doctor__candidates-head">
                      <strong>Proposed selectors from live DOM</strong>
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={acceptingSelectors}
                        onClick={() => {
                          const allSelectors: Record<string, string> = {};
                          for (const [k, candidates] of Object.entries(
                            selectorDoctor.proposed_selectors ?? {},
                          )) {
                            const best = candidates[0];
                            if (best) allSelectors[k] = best.selector;
                          }
                          void handleAcceptSelectors(allSelectors, true);
                        }}
                      >
                        {acceptingSelectors ? 'Saving…' : 'Accept all proposed selectors'}
                      </Button>
                    </div>
                    <ul className="doctor__candidates-list">
                      {Object.entries(selectorDoctor.proposed_selectors).map(([key, candidates]) => {
                        const best = candidates[0];
                        if (!best) return null;
                        return (
                          <li key={key} className="doctor__candidate">
                            <div className="doctor__candidate-info">
                              <strong>{key}</strong>: <code>{best.selector}</code>
                              <span className="muted"> — {best.reason}</span>
                            </div>
                            <Button
                              size="sm"
                              variant="secondary"
                              disabled={acceptingSelectors}
                              onClick={() => void handleAcceptSelectors({ [key]: best.selector }, false)}
                            >
                              Use
                            </Button>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                )}

              {(selectorDoctor.screenshot_path !== null ||
                selectorDoctor.html_path !== null) && (
                <div className="doctor__artifacts">
                  {selectorDoctor.screenshot_path !== null && (
                    <code>{selectorDoctor.screenshot_path}</code>
                  )}
                  {selectorDoctor.html_path !== null && <code>{selectorDoctor.html_path}</code>}
                </div>
              )}
            </div>
          )}
          {selectorDoctorError && (
            <span className="field__error" role="alert">
              {selectorDoctorError}
            </span>
          )}

          <div className="failover">
            <h3 className="failover__title">Multi-provider failover</h3>
            <label className="settings__toggle">
              <input
                type="checkbox"
                checked={failoverEnabled}
                onChange={(e) => setFailoverEnabled(e.target.checked)}
              />
              <span>
                <span className="settings__toggle-label">
                  Automatically switch to backup providers on quota errors
                </span>
                <span className="muted">
                  Each fallback provider opens in its own isolated browser profile directory.
                </span>
              </span>
            </label>
            {availablePresets.length > 0 && (
              <div className="failover__picker">
                <div className="failover__chips">
                  {availablePresets.map((preset) => {
                    const included = failoverOrder.includes(preset.id);
                    return (
                      <Button
                        key={preset.id}
                        size="sm"
                        variant={included ? 'primary' : 'secondary'}
                        onClick={() => toggleFailoverProvider(preset.id)}
                      >
                        {included ? `✓ ${preset.name}` : `+ ${preset.name}`}
                      </Button>
                    );
                  })}
                </div>
                {failoverOrder.length > 0 && (
                  <ol className="failover__order">
                    {failoverOrder.map((id, idx) => (
                      <li key={id} className="failover__order-item">
                        <code>{id}</code>
                        <div className="failover__order-actions">
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={idx === 0}
                            onClick={() => moveFailoverProvider(idx, -1)}
                          >
                            Up
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={idx === failoverOrder.length - 1}
                            onClick={() => moveFailoverProvider(idx, 1)}
                          >
                            Down
                          </Button>
                        </div>
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            )}
          </div>
        </section>
        )}

        {/* Browser selection (R2) */}
        {activeCategory === 'browser' && (
        <section className="settings__section" aria-labelledby="settings-browser-heading">
          <h2 id="settings-browser-heading" className="settings__section-title">
            Browser
          </h2>
          <BrowserSettingsSection />
        </section>
        )}

        {/* System self-check */}
        {activeCategory === 'diagnostics' && (
        <section className="settings__section" aria-labelledby="settings-selfcheck-heading">
          <h2 id="settings-selfcheck-heading" className="settings__section-title">
            System self-check
          </h2>
          <SelfcheckSection />
        </section>
        )}

        {/* TTS slot for Track B */}
        {activeCategory === 'voice' && (
        <section
          className="settings__section"
          aria-labelledby="settings-tts-heading"
          data-slot="settings-tts"
        >
          <h2 id="settings-tts-heading" className="settings__section-title">
            Text-to-Speech (TTS)
          </h2>
          <p className="field__hint">
            Voice, rate, and pitch controls are managed in the Reader&rsquo;s TTS panel.
          </p>
        </section>
        )}

        {activeCategory === 'reading' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Startup &amp; reader</h2>
          <label className="settings__toggle">
            <input
              type="checkbox"
              checked={openReaderOnLaunch}
              onChange={(e) => {
                const next = e.target.checked;
                setOpenReaderOnLaunch(next);
                void handleStartupSetting('ui.openReaderOnLaunch', next);
              }}
            />
            <span>
              <span className="settings__toggle-label">Open my last book on launch</span>
              <span className="muted">
                The app starts straight in the reader at your last position, full window.
                Uncheck to start on the Library instead.
              </span>
            </span>
          </label>
          <label className="settings__toggle">
            <input
              type="checkbox"
              checked={readerDockLayout}
              onChange={(e) => {
                const next = e.target.checked;
                setReaderDockLayout(next);
                void handleStartupSetting(
                  'ui.readerDefaultLayout',
                  next ? 'dock' : 'immersive',
                );
              }}
            />
            <span>
              <span className="settings__toggle-label">Dock the reader beside the library</span>
              <span className="muted">
                Off: the reader uses the whole window. On: it opens as a right-hand panel with
                the novel behind it. The reader's expand button toggles this too.
              </span>
            </span>
          </label>
          <label className="settings__toggle">
            <input
              type="checkbox"
              checked={checkOnLaunch}
              onChange={(e) => {
                const next = e.target.checked;
                setCheckOnLaunch(next);
                void handleStartupSetting('scraper.check_on_launch', next);
              }}
            />
            <span>
              <span className="settings__toggle-label">Check for new chapters at launch</span>
              <span className="muted">
                When enabled, NovelSummary checks your library for newly released chapters each
                time the app starts.
              </span>
            </span>
          </label>
          {adaptersInfo && (
            <div className="field" style={{ marginTop: '0.75rem' }}>
              <span className="field__label">
                Site adapters ({adaptersInfo.adapters.length} loaded)
              </span>
              <span className="field__hint">
                Drop custom <code>.json</code> or <code>.yaml</code> site configs into{' '}
                <code>{adaptersInfo.user_adapters_dir}</code> to add sites without code changes.
              </span>
            </div>
          )}
        </section>
        )}

        {activeCategory === 'providers' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Timing</h2>
          <div className="settings__grid">
            {TIMING_FIELDS.map((field) => (
              <Input
                key={field.key}
                label={field.label}
                type="number"
                min={0}
                value={timing[field.key]}
                onChange={(e) => setTiming((prev) => ({ ...prev, [field.key]: e.target.value }))}
              />
            ))}
          </div>
        </section>
        )}

        {activeCategory === 'providers' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Chat hygiene</h2>
          <div className="settings__grid">
            <Input
              label="New chat every N chapters (1–10)"
              type="number"
              min={1}
              max={NEW_CHAT_MAX}
              value={newChatEveryN}
              onChange={(e) => {
                const raw = e.target.value;
                setNewChatEveryN(
                  raw === '' ? '' : String(Math.min(NEW_CHAT_MAX, Math.max(1, Number.parseInt(raw, 10) || 1))),
                );
              }}
            />
          </div>
          <span className="field__hint">
            Each tab opens a fresh chat every N chapters (and on any anomaly) so long context does
            not pollute later summaries. The number of concurrent tabs lives in Settings → Jobs.
          </span>
        </section>
        )}

        {activeCategory === 'providers' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Provider health</h2>
          <ProviderHealthPanel refreshKey={healthRefreshKey} />
        </section>
        )}

        {activeCategory === 'presets' && (
        <>
        <section className="settings__section card">
          <h2 className="settings__section-title">Summary presets</h2>
          <p className="field__hint">
            Create named prompt presets and assign any preset to an AI provider.
          </p>
          <PromptPresetsPanel />
        </section>
        <SummaryValidatorSection />
        </>
        )}

        {activeCategory === 'export' && (
        <>
        <section className="settings__section card">
          <h2 className="settings__section-title">Export defaults</h2>
          <div className="settings__grid">
            <Select
              label="Format"
              value={exportFormat}
              onValueChange={(value) => setExportFormat(value as ExportFormat)}
              options={FORMAT_OPTIONS}
            />
            <Select
              label="Content mode"
              value={contentMode}
              onValueChange={(value) => setContentMode(value as ContentMode)}
              options={CONTENT_MODE_OPTIONS}
            />
          </div>
        </section>

        <section className="settings__section card">
          <h2 className="settings__section-title">Export location</h2>
          <div className="field">
            <label className="field__label" htmlFor="export-directory">
              Exports folder
            </label>
            <div className="settings__inline-actions">
              <input
                id="export-directory"
                type="text"
                className="field__input"
                placeholder={systemPaths?.default_export_dir ?? 'Default: app data /exports'}
                value={exportDir}
                spellCheck={false}
                onChange={(e) => setExportDir(e.target.value)}
              />
              <Button
                variant="secondary"
                onClick={() =>
                  void dataService
                    .openPath(
                      exportDir.trim() === ''
                        ? (systemPaths?.export_dir ?? '')
                        : exportDir.trim(),
                    )
                    .catch((err: unknown) =>
                      toast({
                        variant: 'error',
                        title: 'Could not open the folder',
                        description: apiErrorMessage(err),
                      }),
                    )
                }
              >
                <FolderOpenIcon size={13} />
                Open folder
              </Button>
              {exportDir !== '' && (
                <Button variant="ghost" onClick={() => setExportDir('')}>
                  Use default
                </Button>
              )}
            </div>
            <span className="field__hint">
              Empty = the default exports folder{systemPaths ? ` (${systemPaths.default_export_dir})` : ''}.
              The folder is created on the next export; ~ and environment variables are expanded.
            </span>
            {systemPaths?.is_custom && (
              <span className="field__hint">
                Currently exporting to: <code>{systemPaths.export_dir}</code>
              </span>
            )}
          </div>
        </section>

        <section className="settings__section card">
          <h2 className="settings__section-title">Export formats</h2>
          <p className="field__hint">
            Power-user control over what goes into EPUB / PDF / TXT exports and how it is laid out.
            Drag the document sections into the order you want. Saved with "Save settings" below.
          </p>
          <ExportFormatEditor
            options={formatOptions}
            onChange={setFormatOptions}
            disabled={saving}
          />
        </section>
        </>
        )}

        {activeCategory === 'library' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Appearance</h2>
          <Select
            label="Theme"
            value={themeChoice}
            onValueChange={(value) => {
              const tc = value as ThemeChoice;
              setThemeChoice(tc);
              document.documentElement.setAttribute('data-theme', tc);
              try { window.localStorage.setItem('ns.theme', tc); } catch {}
            }}
            options={THEME_OPTIONS}
          />
          <span className="field__hint">
            Stored as the "ui.theme" setting (the sidebar toggle is a per-device preference).
          </span>

          <div style={{ marginTop: 'var(--space-4)' }}>
            <Select
              label="Motion & Animations"
              value={reducedMotion}
              onValueChange={(value) => {
                setReducedMotion(value);
                try { window.localStorage.setItem('ns.reduced-motion', value); } catch {}
                if (value === 'system') {
                  document.documentElement.removeAttribute('data-reduced-motion');
                } else {
                  document.documentElement.setAttribute('data-reduced-motion', value);
                }
              }}
              options={REDUCED_MOTION_OPTIONS}
            />
            <span className="field__hint">
              Respects WCAG 2.2 reduced-motion preferences to minimize vestibular triggers.
            </span>
          </div>
        </section>
        )}

        {activeCategory === 'library' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Language &amp; Localization</h2>
          <Select
            label="Display Language"
            value={language}
            onValueChange={(val) => {
              setLanguage(val);
              void changeLanguage(val);
            }}
            options={[
              { value: 'en', label: 'English (United States)' },
              { value: 'es', label: 'Español (Scaffolding)' },
              { value: 'zh', label: '中文 (Scaffolding)' },
            ]}
          />
          <span className="field__hint">
            i18next framework scaffolding with full English catalog and externalized strings.
          </span>
        </section>
        )}

        {activeCategory === 'diagnostics' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">First-Run Setup Wizard</h2>
          <p className="muted" style={{ margin: '0 0 var(--space-3) 0', fontSize: 'var(--text-sm)' }}>
            Re-run the initial onboarding wizard to verify prerequisites, test your AI provider doctor, or add sample library books.
          </p>
          <Button
            variant="secondary"
            onClick={() => useUIStore.getState().setOnboardingModalOpen(true)}
          >
            Launch Setup Wizard
          </Button>
        </section>
        )}

        {activeCategory === 'library' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Notifications</h2>
          <Checkbox
            label="Desktop notifications"
            checked={notificationsEnabled}
            onCheckedChange={(checked) => void handleNotificationsToggle(checked)}
            description="Notify when a job finishes, fails or pauses."
          />
          <span className="field__hint">
            Stored as the "ui.notifications" setting and applied immediately on toggle.
          </span>
        </section>
        )}

        {activeCategory === 'about' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Keyboard shortcuts</h2>
          {SHORTCUT_GROUPS.map((group) => (
            <div key={group.title} className="shortcuts__group">
              <h3 className="shortcuts__group-title">{group.title}</h3>
              <ul className="shortcuts__list">
                {group.shortcuts.map((shortcut) => (
                  <li key={shortcut.action} className="shortcuts__row">
                    <span className="shortcuts__keys">
                      {shortcut.keys.map((key) => (
                        <kbd key={key}>{key}</kbd>
                      ))}
                    </span>
                    <span className="shortcuts__action">{shortcut.action}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </section>
        )}

        {activeCategory === 'backup' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Backup &amp; restore</h2>
          <BackupPanel />
        </section>
        )}

        {activeCategory === 'diagnostics' && (
        <section className="settings__section card">
          <h2 className="settings__section-title">Diagnostics &amp; logs</h2>
          <div className="field">
            <div className="settings__inline-actions">
              <Button
                variant="secondary"
                onClick={() =>
                  void dataService.openLogsFolder().catch((err: unknown) =>
                    toast({
                      variant: 'error',
                      title: 'Could not open logs folder',
                      description: apiErrorMessage(err),
                    }),
                  )
                }
              >
                <FolderOpenIcon size={13} />
                Open logs folder
              </Button>
              <BootTracePanel />
              <Button
                variant="secondary"
                onClick={async () => {
                  try {
                    const diag = await dataService.getDiagnostics();
                    const text = JSON.stringify(diag, null, 2);
                    await navigator.clipboard.writeText(text);
                    toast({
                      variant: 'success',
                      title: 'Diagnostics copied to clipboard',
                      description: 'Redacted system settings and logs copied.',
                    });
                  } catch (err: unknown) {
                    toast({
                      variant: 'error',
                      title: 'Could not copy diagnostics',
                      description: apiErrorMessage(err),
                    });
                  }
                }}
              >
                <CopyIcon size={13} />
                Copy diagnostics
              </Button>
            </div>
            <span className="field__hint">
              Structured JSON sidecar logs are rotated under{' '}
              <code>{systemPaths?.logs_dir ?? 'app data /logs'}</code>.
            </span>
          </div>
        </section>
        )}

        {activeCategory === 'about' && (
        <section className="settings__section card settings__about">
          <h2 className="settings__section-title">About &amp; Updates</h2>
          <p className="settings__about-text">
            NovelSummary v1.0.0 — turn long-running webnovels into per-chapter summaries with a
            free web AI chat. All scraping, summarizing and exporting happens locally.
          </p>
          <div className="field" style={{ marginTop: '0.75rem' }}>
            <div className="settings__inline-actions">
              <Button
                variant="secondary"
                disabled={checkingUpdate}
                onClick={async () => {
                  setCheckingUpdate(true);
                  setUpdateStatus(null);
                  try {
                    const { check } = await import('@tauri-apps/plugin-updater');
                    const update = await check();
                    if (update) {
                      setUpdateStatus(`Version ${update.version} is available!`);
                      toast({
                        variant: 'info',
                        title: 'Update Available',
                        description: `Version ${update.version} is available to install.`,
                      });
                    } else {
                      setUpdateStatus('NovelSummary is up to date (v1.0.0).');
                      toast({
                        variant: 'success',
                        title: 'Up to Date',
                        description: 'You are running the latest version of NovelSummary.',
                      });
                    }
                  } catch (err: unknown) {
                    setUpdateStatus('Could not check for updates (offline or dev mode).');
                    toast({
                      variant: 'error',
                      title: 'Update check failed',
                      description: apiErrorMessage(err),
                    });
                  } finally {
                    setCheckingUpdate(false);
                  }
                }}
              >
                <RefreshIcon size={13} />
                {checkingUpdate ? 'Checking…' : 'Check for updates'}
              </Button>
            </div>
            {updateStatus && <span className="field__hint" style={{ marginTop: '0.35rem' }}>{updateStatus}</span>}
          </div>
          <p className="settings__about-credit" style={{ marginTop: '1rem' }}>
            Built by <strong>@lowkeygud</strong>
          </p>
        </section>
        )}

        <div className="settings__footer">
          <Button variant="primary" disabled={saving} onClick={() => void handleSave()}>
            {saving ? 'Saving…' : 'Save settings'}
          </Button>
        </div>
      </div>
      </SettingsLayout>
    </div>
  );
}
