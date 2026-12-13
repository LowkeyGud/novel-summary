import { describe, it, expect, beforeEach } from 'vitest';
import { useThemeStore } from './themeStore';

describe('useThemeStore', () => {
  beforeEach(() => {
    window.localStorage.clear();
    useThemeStore.getState().setTheme('dark');
  });

  it('updates document.documentElement.dataset.theme and localStorage', () => {
    useThemeStore.getState().setTheme('light');
    expect(useThemeStore.getState().theme).toBe('light');
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(window.localStorage.getItem('ns.theme')).toBe('light');

    useThemeStore.getState().setTheme('sepia');
    expect(useThemeStore.getState().theme).toBe('sepia');
    expect(document.documentElement.dataset.theme).toBe('sepia');
    expect(window.localStorage.getItem('ns.theme')).toBe('sepia');
  });

  it('cycles through dark -> light -> sepia -> dark', () => {
    useThemeStore.getState().cycleTheme();
    expect(useThemeStore.getState().theme).toBe('light');
    useThemeStore.getState().cycleTheme();
    expect(useThemeStore.getState().theme).toBe('sepia');
    useThemeStore.getState().cycleTheme();
    expect(useThemeStore.getState().theme).toBe('dark');
  });
});
