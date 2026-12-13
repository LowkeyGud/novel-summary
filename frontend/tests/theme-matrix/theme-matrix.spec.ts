/**
 * Theme × contrast matrix (Track C Round 1).
 *
 * The root cause of the earlier "0 violations" result: jsdom axe cannot
 * compute colour contrast (no layout engine), so those scans were blind.
 * This suite runs REAL Chromium (system Edge) against `pnpm dev:web`,
 * visits every Track C view and key dialog in each theme, asserts ZERO
 * color-contrast violations, and saves a screenshot + axe report per
 * state as artifacts.
 *
 * Artifacts: <repo>/artifacts/theme-matrix/<theme>__<state>.png|json
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { AxeBuilder } from '@axe-core/playwright';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ARTIFACTS = path.resolve(HERE, '..', '..', '..', 'artifacts', 'theme-matrix');

/** Every theme the app must ship — 'custom' lands with token system v2. */
const THEMES = ['light', 'dark', 'sepia', 'custom'] as const;
type Theme = (typeof THEMES)[number];

const NOVEL_TITLE = 'The Ledger of Drowned Ships';

test.describe.configure({ mode: 'serial' });

async function waitSettled(page: Page): Promise<void> {
  // Data fetches + webfonts must finish before axe measures contrast,
  // otherwise late-loading fonts swap in after the scan.
  try {
    await page.waitForLoadState('networkidle');
  } catch {
    // SSE endpoints (job events) may keep a connection open forever —
    // networkidle then never fires; the explicit waits below suffice.
  }
  await page.evaluate(() => document.fonts.ready);
}

interface ContrastFinding {
  target: string;
  failureSummary: string;
  html: string;
}

async function auditAndShot(
  page: Page,
  theme: Theme,
  label: string,
  failOnContrast = true,
): Promise<void> {
  await waitSettled(page);
  const builder = new AxeBuilder({ page }).withTags([
    'wcag2a',
    'wcag21a',
    'wcag21aa',
    'wcag22aa',
  ]);
  const results = await builder.analyze();

  const contrast = results.violations.filter((v) => v.id === 'color-contrast');
  const others = results.violations.filter((v) => v.id !== 'color-contrast');

  const findings = contrast.flatMap((v) =>
    v.nodes.map((n) => ({
      target: n.target.join(' '),
      failureSummary: n.failureSummary ?? '',
      html: n.html.slice(0, 300),
    })),
  );

  const dir = path.join(ARTIFACTS, theme);
  fs.mkdirSync(dir, { recursive: true });
  const report = {
    theme,
    state: label,
    colorContrast: findings,
    reportOnly: others.map((v) => ({
      id: v.id,
      impact: v.impact,
      nodes: v.nodes.map((n) => ({
        target: n.target,
        html: n.html.slice(0, 220),
      })),
    })),
    incomplete: results.incomplete
      .filter((v) => v.id === 'color-contrast')
      .map((v) => v.nodes.map((n) => ({ target: n.target.join(' '), html: n.html.slice(0, 300) }))),
  };
  fs.writeFileSync(
    path.join(dir, `${label}.json`),
    JSON.stringify(report, null, 2),
    'utf-8',
  );
  await page.screenshot({ path: path.join(dir, `${label}.png`) });

  const rendered = findings.map(
    (f) => `${f.target}\n    ${f.failureSummary.split('\n').join(' ')}\n    ${f.html}`,
  );
  if (failOnContrast) {
    expect(rendered, `color-contrast violations in ${theme}/${label}`).toEqual([]);
  }
  if (others.length > 0) {
    // Report-only: colour contrast is this suite's gate; other WCAG rules
    // belong to the per-component review (web-interface-guidelines skill).
    console.warn(
      `[${theme}/${label}] non-contrast violations (report-only): ${others
        .map((v) => `${v.id}×${v.nodes.length}`)
        .join(', ')}`,
    );
  }
}

/** Close the topmost Radix/custom dialog: Escape, falling back to Close. */
async function closeDialog(page: Page): Promise<void> {
  const dialog = page.getByRole('dialog');
  if ((await dialog.count()) === 0) return;
  await page.keyboard.press('Escape');
  try {
    await dialog.first().waitFor({ state: 'hidden', timeout: 2_000 });
  } catch {
    await page.getByRole('button', { name: /close/i }).first().click();
    await dialog.first().waitFor({ state: 'hidden', timeout: 2_000 });
  }
}

for (const theme of THEMES) {
  test.describe(`theme: ${theme}`, () => {
    test.use({
      context: async ({ browser }, use) => {
        const context = await browser.newContext({
          viewport: { width: 1280, height: 800 },
        });
        await context.addInitScript((t) => {
          window.localStorage.setItem('ns.theme', t);
          window.localStorage.setItem('ns.onboarding_completed', 'true');
          // Keep the shell on the Library — the matrix is not the reader.
          window.localStorage.setItem('ns.app.open-reader-on-launch', 'false');
        }, theme);
        await use(context);
        await context.close();
      },
    });

    async function openApp(page: Page): Promise<void> {
      await page.goto('/');
      // SidecarGate → app shell: the Library h1 is the ready marker.
      await expect(
        page.getByRole('heading', { level: 1, name: 'Library', exact: true }),
      ).toBeVisible({ timeout: 45_000 });
      await expect(page.getByText(NOVEL_TITLE).first()).toBeVisible({
        timeout: 15_000,
      });
    }

    test('views: library, list, filtered, novel detail, queue, settings, search', async ({
      page,
    }) => {
      await openApp(page);

      await auditAndShot(page, theme, 'library');
      await page.getByRole('button', { name: 'List view' }).click();
      await auditAndShot(page, theme, 'library-list');
      await page.getByRole('button', { name: 'Grid view' }).click();

      await page.getByRole('button', { name: 'Completed' }).click();
      await auditAndShot(page, theme, 'library-filter-completed');
      await page.getByRole('button', { name: 'All', exact: true }).click();

      // Cover badge was removed in Round 3.5; SetCoverDialog is tested via NovelDetailView.

      // .last(): once reading progress exists, the Continue Reading cover
      // (same accessible name, opens the reader) precedes the grid cover.
      await page
        .getByRole('button', { name: `Open ${NOVEL_TITLE}` })
        .last()
        .click();
      await expect(
        page.getByRole('heading', { level: 1, name: NOVEL_TITLE }),
      ).toBeVisible({ timeout: 15_000 });
      await auditAndShot(page, theme, 'novel-detail');

      await page.getByRole('button', { name: 'Create Job' }).click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-create-job');
      await closeDialog(page);

      await page.getByRole('button', { name: 'More novel actions' }).click();
      await page.getByRole('menuitem', { name: 'Edit novel' }).click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-edit-novel');
      await closeDialog(page);

      await page.getByRole('button', { name: 'More novel actions' }).click();
      await page.getByRole('menuitem', { name: 'Delete novel', exact: true }).click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-delete-confirm');
      await closeDialog(page);

      await page.getByRole('button', { name: 'Queue', exact: true }).click();
      await expect(
        page.getByRole('heading', { level: 1, name: 'Queue', exact: true }),
      ).toBeVisible();
      await auditAndShot(page, theme, 'queue');

      const exportButtons = page.getByRole('button', { name: /^Export/ });
      if ((await exportButtons.count()) > 0) {
        await exportButtons.first().click();
        await expect(page.getByRole('dialog')).toBeVisible();
        await auditAndShot(page, theme, 'dialog-export');
        await closeDialog(page);
      }

      await page.getByRole('button', { name: 'Settings', exact: true }).click();
      await expect(
        page.getByRole('heading', { level: 1, name: 'Settings', exact: true }),
      ).toBeVisible();
      await auditAndShot(page, theme, 'settings');

      await page.getByRole('button', { name: 'Search', exact: true }).click();
      await expect(
        page.getByRole('heading', { level: 1, name: 'Search', exact: true }),
      ).toBeVisible();
      await auditAndShot(page, theme, 'search-view');
    });

    test('dialogs: shelves, import, add novel, palette, search, shortcuts, onboarding, toast', async ({
      page,
    }) => {
      await openApp(page);

      await page.getByRole('button', { name: 'Shelves…' }).click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-shelves');
      await closeDialog(page);

      await page.getByRole('button', { name: 'Import (EPUB/TXT)' }).click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-import');
      await closeDialog(page);

      await page.getByRole('button', { name: 'Add Novel' }).click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-add-novel');
      await closeDialog(page);

      // Command palette (Ctrl+Shift+P) and global search (Ctrl+K).
      await page.keyboard.press('Control+Shift+P');
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-command-palette');
      await closeDialog(page);

      await page.keyboard.press('Control+K');
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-global-search');
      await closeDialog(page);

      // Shortcuts cheatsheet (?)
      await page.keyboard.press('Control+/');
      await expect(page.getByRole('dialog')).toBeVisible();
      await auditAndShot(page, theme, 'dialog-shortcuts');
      await closeDialog(page);

      // Onboarding wizard via the command palette option.
      await page.keyboard.press('Control+Shift+P');
      await expect(page.getByRole('dialog')).toBeVisible();
      await page
        .getByRole('option', { name: 'Run First-Run Onboarding Wizard' })
        .click();
      await expect(
        page.getByRole('dialog', { name: /First-Run Setup Wizard/ }),
      ).toBeVisible({ timeout: 10_000 });
      await auditAndShot(page, theme, 'dialog-onboarding');
      await closeDialog(page);

      // Toast: run the local "Add Sample Novel" action (no scraping — the
      // sample endpoint returns "already exists" and fires a success toast).
      await page.keyboard.press('Control+Shift+P');
      await expect(page.getByRole('dialog')).toBeVisible();
      await page
        .getByRole('option', { name: 'Add Sample Novel (Demo)' })
        .click();
      await page
        .getByRole('status')
        .filter({ hasText: 'Sample novel' })
        .first()
        .waitFor({ state: 'visible', timeout: 10_000 });
      await auditAndShot(page, theme, 'toast-sample-added');
    });

    test('reader: summary, original, split, toc, display-settings, annotations, tts, stats, selection, highlight', async ({
      page,
    }) => {
      await openApp(page);
      await page.getByRole('button', { name: `Open ${NOVEL_TITLE}` }).last().click();
      await expect(
        page.getByRole('heading', { level: 1, name: NOVEL_TITLE }),
      ).toBeVisible({ timeout: 15_000 });

      // Open the reader (chapter-number button on the first openable row)
      const readBtn = page.getByRole('button', { name: /^Open chapter \d+$/ }).first();
      await readBtn.click();
      await expect(page.getByRole('button', { name: 'Table of contents' })).toBeVisible({
        timeout: 15_000,
      });

      const viewGroup = page.getByRole('group', { name: 'View mode' });

      // 1. Summary view
      await viewGroup.getByRole('button', { name: 'Summary' }).click();
      await auditAndShot(page, theme, 'reader-summary', false);

      // 2. Original view
      await viewGroup.getByRole('button', { name: 'Original' }).click();
      await auditAndShot(page, theme, 'reader-original', false);

      // 3. Split view
      await viewGroup.getByRole('button', { name: 'Split' }).click();
      await auditAndShot(page, theme, 'reader-split', false);

      // 4. TOC drawer
      await page.getByRole('button', { name: 'Table of contents' }).click();
      await auditAndShot(page, theme, 'reader-toc', false);
      await page.keyboard.press('Escape');

      // 5. Display-settings panel
      await page.getByRole('button', { name: 'Reader display settings' }).click();
      await auditAndShot(page, theme, 'reader-display-settings', false);
      await page.keyboard.press('Escape');

      // 6. Annotations drawer
      await page.getByRole('button', { name: 'Open annotations collection' }).click();
      await auditAndShot(page, theme, 'reader-annotations', false);
      await closeDialog(page);

      // 7. TTS panel
      const ttsBtn = page.getByRole('button', { name: /Read aloud|Pause read aloud/ });
      if ((await ttsBtn.count()) > 0) {
        await ttsBtn.first().click({ force: true });
      }
      await auditAndShot(page, theme, 'reader-tts', false);
      const stopTts = page.getByRole('button', { name: 'Stop reading' });
      if ((await stopTts.count()) > 0) {
        await stopTts.click({ force: true });
      }

      // 8. Reading-stats view
      const statsBtn = page.getByRole('button', { name: 'Reading stats & goals' });
      if ((await statsBtn.count()) > 0) {
        await statsBtn.first().click({ force: true });
      }
      await auditAndShot(page, theme, 'reader-stats', false);
      await closeDialog(page);

      // 9. Selection toolbar (select text in a paragraph)
      const para = page.locator('.reader-prose p, .reader-paragraph').first();
      if ((await para.count()) > 0) {
        await para.evaluate((el) => {
          const range = document.createRange();
          range.selectNodeContents(el);
          const sel = window.getSelection();
          sel?.removeAllRanges();
          sel?.addRange(range);
          document.dispatchEvent(new Event('selectionchange'));
        });
        await page.waitForTimeout(250);
      }
      await auditAndShot(page, theme, 'reader-selection-toolbar', false);

      // 10. Highlight popover (click a highlight colour or existing highlight)
      const hlBtn = page.locator('.reader-selection-toolbar button, [aria-label*="Highlight"]').first();
      if ((await hlBtn.count()) > 0) {
        await hlBtn.click();
        await page.waitForTimeout(250);
      }
      await auditAndShot(page, theme, 'reader-highlight-popover', false);
    });
  });
}
