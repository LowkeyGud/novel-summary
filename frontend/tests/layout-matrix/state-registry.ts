import type { Page } from '@playwright/test';

export interface UiStateEntry {
  id: string;
  label: string;
  kind: 'view' | 'overlay';
  /** CSS selector for the primary overlay panel when kind === 'overlay'. */
  panelSelector?: string;
  /** Tracking ID if this state is known-failing on the Round 3 baseline. */
  knownFailingId?: string;
  navigate: (page: Page) => Promise<void>;
}

/**
 * Central UI state registry for the Playwright Layout Matrix.
 * Other tracks: add one entry here for every new view, drawer, dialog, or sheet.
 */
export const UI_STATE_REGISTRY: UiStateEntry[] = [
  {
    id: 'library',
    label: 'Library',
    kind: 'view',
    navigate: async (page) => {
      await page.goto('/');
      await page.waitForSelector('main');
    },
  },
  {
    id: 'queue',
    label: 'Queue',
    kind: 'view',
    navigate: async (page) => {
      await page.goto('/');
      await page.waitForSelector('main');
      const btn = page.getByRole('button', { name: /queue/i }).first();
      if (await btn.isVisible()) await btn.click();
    },
  },
  {
    id: 'settings',
    label: 'Settings',
    kind: 'view',
    navigate: async (page) => {
      await page.goto('/');
      await page.waitForSelector('main');
      const btn = page.getByRole('button', { name: /settings/i }).first();
      if (await btn.isVisible()) await btn.click();
    },
  },
  {
    id: 'command-palette',
    label: 'Command Palette',
    kind: 'overlay',
    panelSelector: '[role="dialog"]',
    navigate: async (page) => {
      await page.goto('/');
      await page.keyboard.press('Control+k');
    },
  },
];
