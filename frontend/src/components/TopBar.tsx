import { Search, Sun, Moon, BookOpen, Palette } from 'lucide-react';

export interface TopBarProps {
  view?: string;
  novelTitle?: string | null;
  theme: 'dark' | 'light' | 'sepia' | 'custom';
  onToggleTheme: () => void;
  onOpenCommandPalette: () => void;
  onNavigateLibrary: () => void;
  activeJobsCount?: number;
  onOpenQueue?: () => void;
}

const THEME_LABELS: Record<TopBarProps['theme'], string> = {
  light: 'Light',
  dark: 'Dark',
  sepia: 'Sepia',
  custom: 'Custom',
};

function ThemeIcon({ theme }: { theme: TopBarProps['theme'] }) {
  if (theme === 'dark') return <Moon size={15} strokeWidth={1.75} />;
  if (theme === 'sepia') return <BookOpen size={15} strokeWidth={1.75} />;
  if (theme === 'custom') return <Palette size={15} strokeWidth={1.75} />;
  return <Sun size={15} strokeWidth={1.75} />;
}

export function TopBar({
  novelTitle,
  theme,
  onToggleTheme,
  onOpenCommandPalette,
  onNavigateLibrary,
  activeJobsCount = 0,
  onOpenQueue,
}: TopBarProps) {
  return (
    <header className="topbar" aria-label="Workspace header">
      <div className="topbar__breadcrumbs">
        {novelTitle ? (
          <nav aria-label="Breadcrumb">
            <button
              type="button"
              className="topbar__crumb-link"
              onClick={onNavigateLibrary}
            >
              Library
            </button>
            <span className="topbar__crumb-sep" aria-hidden="true">
              /
            </span>
            <span className="topbar__crumb-current" title={novelTitle}>
              {novelTitle}
            </span>
          </nav>
        ) : null}
      </div>

      <div className="topbar__actions">
        {activeJobsCount > 0 && onOpenQueue ? (
          <button
            type="button"
            className="ns-chip ns-chip--accent"
            onClick={onOpenQueue}
            data-testid="topbar-jobs-pill"
          >
            <span
              style={{
                width: 6,
                height: 6,
                borderRadius: '9999px',
                backgroundColor: 'var(--accent)',
              }}
              aria-hidden="true"
            />
            <span>{activeJobsCount} running</span>
          </button>
        ) : null}
        <button
          type="button"
          className="topbar__search-btn"
          onClick={onOpenCommandPalette}
          aria-label="Open command palette (Ctrl+K)"
        >
          <Search size={14} strokeWidth={1.75} aria-hidden="true" />
          <span className="topbar__search-label">Search novels, chapters, commands…</span>
          <kbd className="topbar__kbd">Ctrl K</kbd>
        </button>

        <button
          type="button"
          className="topbar__icon-btn"
          onClick={onToggleTheme}
          aria-label={`Theme: ${THEME_LABELS[theme]}. Click to cycle theme`}
          title={`Theme: ${THEME_LABELS[theme]}`}
        >
          <ThemeIcon theme={theme} />
          <span className="topbar__theme-text">{THEME_LABELS[theme]}</span>
        </button>
      </div>
    </header>
  );
}
