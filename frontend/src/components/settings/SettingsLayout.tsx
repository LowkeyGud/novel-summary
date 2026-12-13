import { useEffect, useRef, type ReactNode } from 'react';
import { cx } from '../../lib/cx';
import { Button } from '../Button';
import { Input } from '../Input';

export type SettingsCategoryId =
  | 'library'
  | 'reading'
  | 'providers'
  | 'browser'
  | 'presets'
  | 'jobs'
  | 'voice'
  | 'export'
  | 'backup'
  | 'diagnostics'
  | 'about';

export interface SettingsCategoryMeta {
  id: SettingsCategoryId;
  label: string;
  description: string;
  keywords: string[];
  badge?: 'warn' | 'error' | null;
}

export const SETTINGS_CATEGORIES: SettingsCategoryMeta[] = [
  {
    id: 'library',
    label: 'Library & Display',
    description: 'Theme, content width, sidebar layout, and launch behavior.',
    keywords: ['theme', 'dark', 'light', 'sepia', 'custom', 'width', 'sidebar', 'launch', 'language', 'appearance'],
  },
  {
    id: 'reading',
    label: 'Reading Defaults',
    description: 'Reader layout, reading speed, and resume behavior.',
    keywords: ['reader', 'dock', 'immersive', 'wpm', 'speed', 'resume'],
  },
  {
    id: 'providers',
    label: 'Providers',
    description: 'AI chat site presets, selector recorder, Doctor, and failover.',
    keywords: ['provider', 'ai', 'selector', 'recorder', 'doctor', 'repair', 'timing', 'cooldown', 'failover'],
  },
  {
    id: 'browser',
    label: 'Browser',
    description: 'Scraper and AI browser selection, validation, and launch mode.',
    keywords: ['browser', 'edge', 'chrome', 'brave', 'validate', 'launch', 'attach', 'compatibility'],
  },
  {
    id: 'presets',
    label: 'Summaries & Presets',
    description: 'Custom summary prompts, placeholder chips, and provider mapping.',
    keywords: ['prompt', 'preset', 'summary', 'concise', 'detailed', 'mapping', 'resolve', 'validator', 'echo', 'guard'],
  },
  {
    id: 'jobs',
    label: 'Jobs & Performance',
    description: 'Parallel summarization lanes (1-50) and live lane status.',
    keywords: ['lanes', 'parallel', 'jobs', 'performance', 'ram', 'tabs', 'concurrency'],
  },
  {
    id: 'voice',
    label: 'Voice (TTS)',
    description: 'Text-to-speech voices, rate, pitch, and neural voice packs.',
    keywords: ['tts', 'voice', 'speech', 'rate', 'pitch', 'pack', 'neural'],
  },
  {
    id: 'export',
    label: 'Export',
    description: 'Export destination folder, free space, and per-format defaults.',
    keywords: ['export', 'folder', 'epub', 'pdf', 'txt', 'browse', 'path'],
  },
  {
    id: 'backup',
    label: 'Backup',
    description: 'Database backup zip export, restore, and weekly auto-backup.',
    keywords: ['backup', 'restore', 'zip', 'database', 'weekly'],
  },
  {
    id: 'diagnostics',
    label: 'Diagnostics',
    description: 'System self-check, logs folder, and troubleshooting.',
    keywords: ['selfcheck', 'self-check', 'diagnostics', 'logs', 'health', 'fix'],
  },
  {
    id: 'about',
    label: 'About & Updates',
    description: 'App version, keyboard shortcuts, and startup trace.',
    keywords: ['about', 'version', 'update', 'shortcuts', 'boot', 'trace'],
  },
];

export interface SettingsLayoutProps {
  activeCategory: SettingsCategoryId;
  onSelectCategory: (id: SettingsCategoryId) => void;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  modifiedOnly: boolean;
  onToggleModifiedOnly: () => void;
  diagnosticsBadge?: 'warn' | 'error' | null;
  children: ReactNode;
}

export function SettingsLayout({
  activeCategory,
  onSelectCategory,
  searchQuery,
  onSearchChange,
  modifiedOnly,
  onToggleModifiedOnly,
  diagnosticsBadge,
  children,
}: SettingsLayoutProps) {
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        searchRef.current?.focus();
        searchRef.current?.select();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const q = searchQuery.trim().toLowerCase();
  const filteredCategories = q
    ? SETTINGS_CATEGORIES.filter(
        (c) =>
          c.label.toLowerCase().includes(q) ||
          c.description.toLowerCase().includes(q) ||
          c.keywords.some((k) => k.includes(q)),
      )
    : SETTINGS_CATEGORIES;

  return (
    <div className="settings-shell">
      <aside className="settings-nav" aria-label="Settings categories">
        <div className="settings-nav__search">
          <Input
            ref={searchRef}
            label="Search settings"
            type="search"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search settings (Ctrl+F)"
            aria-label="Search settings"
          />
          <label className="settings-nav__filter">
            <input
              type="checkbox"
              checked={modifiedOnly}
              onChange={onToggleModifiedOnly}
            />
            <span>Modified from default</span>
          </label>
        </div>

        <nav className="settings-nav__list">
          {filteredCategories.map((cat) => {
            const isActive = cat.id === activeCategory;
            const badge = cat.id === 'diagnostics' ? diagnosticsBadge : cat.badge;
            return (
              <button
                key={cat.id}
                type="button"
                className={cx('settings-nav__item', isActive && 'is-active')}
                aria-current={isActive ? 'page' : undefined}
                onClick={() => onSelectCategory(cat.id)}
              >
                <span className="settings-nav__label">{cat.label}</span>
                {badge && (
                  <span
                    className={cx('settings-nav__dot', `settings-nav__dot--${badge}`)}
                    aria-label={badge === 'error' ? 'Issues found' : 'Warnings'}
                  />
                )}
              </button>
            );
          })}
          {filteredCategories.length === 0 && (
            <p className="settings-nav__empty">No matching categories.</p>
          )}
        </nav>
      </aside>

      <div className="settings-content">{children}</div>
    </div>
  );
}

export interface SettingRowProps {
  id: string;
  label: string;
  description?: string;
  modified?: boolean;
  onReset?: () => void;
  highlighted?: boolean;
  children: ReactNode;
}

export function SettingRow({
  id,
  label,
  description,
  modified,
  onReset,
  highlighted,
  children,
}: SettingRowProps) {
  return (
    <div
      id={`setting-${id}`}
      data-setting-id={id}
      className={cx(
        'setting-row',
        modified && 'is-modified',
        highlighted && 'is-highlighted',
      )}
    >
      <div className="setting-row__info">
        <div className="setting-row__label-line">
          <label className="setting-row__label" htmlFor={id}>
            {label}
          </label>
          {modified && onReset && (
            <Button
              size="sm"
              variant="ghost"
              onClick={onReset}
              title={`Reset ${label} to default`}
            >
              Reset
            </Button>
          )}
        </div>
        {description && <p className="setting-row__desc">{description}</p>}
      </div>
      <div className="setting-row__control">{children}</div>
    </div>
  );
}

export interface AdvancedGroupProps {
  title?: string;
  defaultOpen?: boolean;
  children: ReactNode;
}

export function AdvancedGroup({
  title = 'Advanced',
  defaultOpen = false,
  children,
}: AdvancedGroupProps) {
  return (
    <details className="settings-advanced" open={defaultOpen}>
      <summary className="settings-advanced__summary">{title}</summary>
      <div className="settings-advanced__body">{children}</div>
    </details>
  );
}
