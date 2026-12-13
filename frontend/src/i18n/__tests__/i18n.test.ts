import { describe, it, expect } from 'vitest';
import i18n, { changeLanguage } from '../index';
import en from '../locales/en.json';

describe('i18n scaffolding', () => {
  it('initializes with English as the primary language', () => {
    expect(i18n.isInitialized).toBe(true);
    expect(i18n.language).toBe('en');
  });

  it('resolves core app and navigation strings', () => {
    expect(i18n.t('app.name')).toBe('NovelSummary');
    expect(i18n.t('app.tagline')).toBe('Scrape · Summarize · Export');
    expect(i18n.t('nav.library')).toBe('Library');
    expect(i18n.t('nav.queue')).toBe('Queue');
    expect(i18n.t('nav.settings')).toBe('Settings');
  });

  it('contains complete catalogs for all application modules', () => {
    expect(en.common.save).toBe('Save');
    expect(en.common.cancel).toBe('Cancel');
    expect(en.library.title).toBe('Novel Library');
    expect(en.library.emptyTitle).toBe('Your library is empty');
    expect(en.queue.title).toBe('Job Queue');
    expect(en.settings.appearance).toBe('Appearance');
    expect(en.commandPalette.placeholder).toBe('Type a command or search actions… (Esc to close)');
    expect(en.onboarding.title).toBe('First-Run Setup Wizard');
  });

  it('supports changing languages with fallback to English', async () => {
    await changeLanguage('es');
    expect(i18n.language).toBe('es');
    // Fallback translation returns English string
    expect(i18n.t('app.name')).toBe('NovelSummary');

    // Restore to en
    await changeLanguage('en');
    expect(i18n.language).toBe('en');
  });
});
