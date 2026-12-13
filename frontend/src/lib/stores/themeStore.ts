import { create } from 'zustand';

export type Theme = 'dark' | 'light' | 'sepia' | 'custom';

const THEME_STORAGE_KEY = 'ns.theme';

function readStoredTheme(): Theme {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === 'light' || stored === 'dark' || stored === 'sepia' || stored === 'custom') {
      return stored;
    }
  } catch {
    // localStorage may be unavailable
  }
  return 'dark';
}

function applyThemeToDom(theme: Theme): void {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = theme;
  }
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Best-effort persistence
  }
}

interface ThemeState {
  theme: Theme;
  setTheme: (theme: Theme) => void;
  cycleTheme: () => void;
}

const THEME_ORDER: Theme[] = ['dark', 'light', 'sepia'];

export const useThemeStore = create<ThemeState>((set, get) => {
  const initial = readStoredTheme();
  applyThemeToDom(initial);
  return {
    theme: initial,
    setTheme: (theme: Theme) => {
      applyThemeToDom(theme);
      set({ theme });
    },
    cycleTheme: () => {
      const current = get().theme;
      const idx = THEME_ORDER.indexOf(current);
      const next = THEME_ORDER[(idx + 1) % THEME_ORDER.length];
      applyThemeToDom(next);
      set({ theme: next });
    },
  };
});
