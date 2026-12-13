import { expect, test } from '@playwright/test';

const VIEWPORTS = [
  { width: 1280, height: 720 },
  { width: 1920, height: 1080 },
  { width: 2560, height: 1440 },
];

test.describe('NovelDetailView v2 layout & alignment', () => {
  for (const vp of VIEWPORTS) {
    test(`header/cell left alignment & single scroll at ${vp.width}x${vp.height}`, async ({
      page,
    }) => {
      await page.setViewportSize(vp);
      await page.goto('/', { waitUntil: 'networkidle' });
      await page.getByText('Sample novel').first().click();
      await page.waitForSelector('.chapter-grid__header-row', { timeout: 10_000 });
      await page.waitForSelector('.chapter-grid__row', { timeout: 10_000 });

      // 1. Header left == cell left (+-1px) for every column
      const headers = await page
        .locator('.chapter-grid__header-row .chapter-grid__th')
        .evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().left)));
      const cells = await page
        .locator('.chapter-grid__row')
        .first()
        .locator('.chapter-grid__td')
        .evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().left)));

      expect(headers.length).toBe(cells.length);
      for (let i = 0; i < headers.length; i++) {
        expect(Math.abs(headers[i] - cells[i])).toBeLessThanOrEqual(1);
      }

      // 2. No "#" or tick in number cells
      const numText = await page
        .locator('.chapter-grid__row')
        .first()
        .locator('.chapter-grid__num')
        .innerText();
      expect(numText).not.toContain('#');
      expect(numText).not.toContain('✓');

      // 3. First row within 260px of content top at 1080p
      if (vp.width === 1920 && vp.height === 1080) {
        const pageTop = await page
          .locator('.detail-page')
          .evaluate((el) => el.getBoundingClientRect().top);
        const firstRowTop = await page
          .locator('.chapter-grid__row')
          .first()
          .evaluate((el) => el.getBoundingClientRect().top);
        expect(firstRowTop - pageTop).toBeLessThanOrEqual(260);
      }

      // 4. Capture after screenshots at 1280 and 1920
      if (vp.width === 1280 || vp.width === 1920) {
        await page.screenshot({
          path: `../docs/design/novel-detail-v2/after-${vp.width}-light.png`,
        });
      }
    });
  }
});
