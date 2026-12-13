import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';
import { UI_STATE_REGISTRY } from './state-registry';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ARTIFACTS = path.resolve(HERE, '..', '..', '..', 'artifacts', 'layout-matrix');

const WIDTHS = [900, 1280, 1920, 2560] as const;
const THEMES = ['light', 'dark', 'sepia', 'custom'] as const;

for (const state of UI_STATE_REGISTRY) {
  for (const width of WIDTHS) {
    for (const theme of THEMES) {
      test(`${state.id} @ ${width}px [${theme}]`, async ({ page }) => {
        if (state.knownFailingId) {
          test.fail(true, `Baseline known-failing (${state.knownFailingId})`);
        }

        await page.setViewportSize({ width, height: 900 });
        await state.navigate(page);
        await page.evaluate((t) => {
          document.documentElement.setAttribute('data-theme', t);
        }, theme);
        await page.evaluate(() => document.fonts.ready);

        const metrics = await page.evaluate(
          ({ vw, vh, kind, panelSelector }) => {
            const docEl = document.documentElement;
            const horizontalOverflow = docEl.scrollWidth > docEl.clientWidth;

            const main = document.querySelector('main');
            const mainRect = main ? main.getBoundingClientRect() : null;
            const gutter = Math.min(40, Math.max(16, vw * 0.025));
            const minRightEdge = vw - (gutter + 8);
            const mainFillsWidth = mainRect ? mainRect.right >= minRightEdge : false;

            const panels = panelSelector
              ? Array.from(document.querySelectorAll(panelSelector)).filter((el) => {
                  const r = el.getBoundingClientRect();
                  return r.width > 0 && r.height > 0;
                })
              : [];

            const overlayClipped = panels.some((el) => {
              const r = el.getBoundingClientRect();
              return r.left < 0 || r.top < 0 || r.right > vw || r.bottom > vh;
            });

            const duplicatePanels = kind === 'overlay' && panels.length > 1;

            // Cover aspect ratio 2:3 +/- 2% (0.667 +/- 0.013)
            const covers = Array.from(document.querySelectorAll('img[data-cover], .novel-cover img'));
            const badCovers = covers.filter((img) => {
              const r = img.getBoundingClientRect();
              if (r.width === 0 || r.height === 0) return false;
              const ratio = r.width / r.height;
              return Math.abs(ratio - 2 / 3) > (2 / 3) * 0.02;
            }).length;

            // Page title appears at most once per view
            const h1Count = document.querySelectorAll('main h1').length;

            // Sidebar NavItem: icon and label share a horizontal row
            const navItems = Array.from(document.querySelectorAll('.ns-nav-item'));
            const badNavItems = navItems.filter((item) => {
              const icon = item.querySelector('.ns-nav-item__icon')?.getBoundingClientRect();
              const label = item.querySelector('.ns-nav-item__label')?.getBoundingClientRect();
              if (!icon || !label || label.width === 0) return false;
              return icon.right > label.left + 2 || Math.abs((icon.top + icon.bottom) / 2 - (label.top + label.bottom) / 2) > 8;
            }).length;

            // <Page> direct child block alignment & gap checks
            const pageEl = document.querySelector('[data-testid="page-container"]');
            let pageBlocksAligned = true;
            let pageBlocksGapOk = true;
            if (pageEl) {
              const children = Array.from(pageEl.children).filter((el) => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
              });
              if (children.length > 1) {
                const firstRect = children[0].getBoundingClientRect();
                for (let i = 1; i < children.length; i++) {
                  const r = children[i].getBoundingClientRect();
                  const prev = children[i - 1].getBoundingClientRect();
                  if (Math.abs(r.left - firstRect.left) > 2 || Math.abs(r.right - firstRect.right) > 2) {
                    pageBlocksAligned = false;
                  }
                  if (r.top - prev.bottom < 15.5) {
                    pageBlocksGapOk = false;
                  }
                }
              }
            }

            return {
              horizontalOverflow,
              mainFillsWidth,
              mainRight: mainRect?.right ?? 0,
              minRightEdge,
              overlayClipped,
              duplicatePanels,
              badCovers,
              h1Count,
              badNavItems,
              pageBlocksAligned,
              pageBlocksGapOk,
            };
          },
          { vw: width, vh: 900, kind: state.kind, panelSelector: state.panelSelector },
        );

        fs.mkdirSync(ARTIFACTS, { recursive: true });
        fs.writeFileSync(
          path.join(ARTIFACTS, `${state.id}__${width}__${theme}.json`),
          JSON.stringify({ state: state.id, width, theme, ...metrics }, null, 2),
        );

        expect(metrics.horizontalOverflow, 'No horizontal page overflow').toBe(false);
        if (width >= 1920 && state.kind === 'view') {
          expect(
            metrics.mainFillsWidth,
            `main.right (${metrics.mainRight}) >= ${metrics.minRightEdge}`,
          ).toBe(true);
        }
        expect(metrics.overlayClipped, 'Overlay fully inside viewport').toBe(false);
        expect(metrics.duplicatePanels, 'No duplicate panels').toBe(false);
        expect(metrics.badCovers, 'Cover images 2:3 +/- 2%').toBe(0);
        if (state.kind === 'view') {
          expect(metrics.h1Count, 'Page title appears at most once').toBeLessThanOrEqual(1);
          expect(metrics.badNavItems, 'Sidebar NavItem icon and label share a row').toBe(0);
          expect(metrics.pageBlocksAligned, '<Page> direct children share left/right edges').toBe(true);
          expect(metrics.pageBlocksGapOk, '<Page> consecutive blocks have >= 16px gap').toBe(true);
        }
      });
    }
  }
}
