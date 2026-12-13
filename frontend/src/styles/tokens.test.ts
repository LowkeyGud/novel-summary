/**
 * Token system v2 contract (Track C Round 1).
 *
 * 1. Every theme (light/dark/sepia/custom) defines the full semantic set.
 * 2. Every foreground/background pairing meets WCAG AA — 4.5:1 text,
 *    3:1 UI. This is the machine-readable half of the audit: axe cannot
 *    see disabled/hover pairings, so they are proven here from the token
 *    values themselves (docs/design/CONTRAST-AUDIT.md §1).
 * 3. No raw hex/rgb colours in component CSS or inline styles outside the
 *    token files (documented allowlist below).
 *
 * Source of truth: src/styles/tokens.css — parsed directly so the test
 * can never drift from the values the app ships.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(HERE, '..');

type Tokens = Record<string, string>;

function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, '');
}

function extractBlock(css: string, selector: string): Tokens {
  const idx = css.indexOf(selector);
  if (idx === -1) throw new Error(`selector not found: ${selector}`);
  const open = css.indexOf('{', idx);
  let depth = 0;
  let end = open;
  for (let i = open; i < css.length; i++) {
    if (css[i] === '{') depth++;
    if (css[i] === '}') {
      depth--;
      if (depth === 0) {
        end = i;
        break;
      }
    }
  }
  const body = css.slice(open + 1, end);
  const tokens: Tokens = {};
  for (const m of body.matchAll(/--([a-z0-9-]+)\s*:\s*([^;]+);/gi)) {
    tokens[m[1].toLowerCase()] = m[2].trim();
  }
  return tokens;
}

function readTokensCss(): string {
  return stripComments(readFileSync(path.join(SRC, 'styles', 'tokens.css'), 'utf-8'));
}

function parseHex(value: string): [number, number, number] | null {
  const m = /^#([0-9a-f]{6})$/i.exec(value.trim());
  if (!m) return null;
  const int = parseInt(m[1], 16);
  return [(int >> 16) & 255, (int >> 8) & 255, int & 255];
}

/** WCAG 2.x relative contrast ratio. Returns null for non-plain-colour values. */
function contrast(fg: string, bg: string): number | null {
  const a = parseHex(fg);
  const b = parseHex(bg);
  if (!a || !b) return null;
  const lum = ([r, g, bl]: [number, number, number]) => {
    const lin = [r, g, bl].map((c) => {
      const s = c / 255;
      return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
  };
  const l1 = lum(a);
  const l2 = lum(b);
  const [hi, lo] = l1 > l2 ? [l1, l2] : [l2, l1];
  return (hi + 0.05) / (lo + 0.05);
}

const THEMES: Record<string, string> = {
  light: ':root',
  dark: "[data-theme='dark']",
  sepia: "[data-theme='sepia']",
  custom: "[data-theme='custom']",
};

const REQUIRED = [
  'surface-0',
  'surface-1',
  'surface-2',
  'surface-3',
  'text-primary',
  'text-secondary',
  'text-muted',
  'text-disabled',
  'border-subtle',
  'border-strong',
  'accent',
  'accent-hover',
  'on-accent',
  'success-bg',
  'success-fg',
  'success-border',
  'warning-bg',
  'warning-fg',
  'warning-border',
  'danger-bg',
  'danger-fg',
  'danger-border',
  'info-bg',
  'info-fg',
  'info-border',
  'focus-ring',
  'overlay-scrim',
  'chart-1',
  'chart-2',
  'chart-3',
  'chart-4',
  'chart-5',
  'chart-6',
  'shadow-1',
  'shadow-2',
  'shadow-3',
];

const THEMED = new Map<string, Tokens>();
for (const [name, selector] of Object.entries(THEMES)) {
  THEMED.set(name, extractBlock(readTokensCss(), selector));
}

describe('token system v2', () => {
  it.each(Object.keys(THEMES))('%s defines every semantic token', (theme) => {
    const tokens = THEMED.get(theme)!;
    const missing = REQUIRED.filter((t) => !(t in tokens));
    expect(missing, `missing tokens in ${theme}`).toEqual([]);
    for (const t of REQUIRED) {
      // Semantic colour tokens must be plain values the browser can paint
      // directly — var() indirection would break the pairing assertions.
      // Shadows and the scrim are composite/alpha values, not pairing pairs.
      if (t.startsWith('shadow') || t === 'overlay-scrim') continue;
      expect(tokens[t], `${theme}.${t}`).toMatch(/^#/);
    }
  });

  it.each(Object.keys(THEMES))('%s text tokens meet 4.5:1 on every surface', (theme) => {
    const t = THEMED.get(theme)!;
    for (const text of ['text-primary', 'text-secondary', 'text-muted']) {
      for (const surface of ['surface-0', 'surface-1', 'surface-2', 'surface-3']) {
        const ratio = contrast(t[text], t[surface]);
        expect(ratio, `${theme}: ${text} on ${surface}`).not.toBeNull();
        expect(ratio!, `${theme}: ${text} on ${surface}`).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it.each(Object.keys(THEMES))('%s UI tokens meet 3:1 on their surfaces', (theme) => {
    const t = THEMED.get(theme)!;
    // Accent is used for buttons, links, active states on every surface.
    for (const surface of ['surface-0', 'surface-1', 'surface-2']) {
      expect(contrast(t['accent'], t[surface]), `${theme}: accent on ${surface}`).toBeGreaterThanOrEqual(3);
    }
    expect(contrast(t['accent-hover'], t['surface-1']), `${theme}: accent-hover on surface-1`).toBeGreaterThanOrEqual(3);
    // Component boundaries (inputs, checkboxes) — WCAG 1.4.11.
    expect(contrast(t['border-strong'], t['surface-1']), `${theme}: border-strong on surface-1`).toBeGreaterThanOrEqual(3);
    expect(contrast(t['border-strong'], t['surface-0']), `${theme}: border-strong on surface-0`).toBeGreaterThanOrEqual(3);
    // Focus ring must be visible on any surface (WCAG 2.4.7/1.4.11).
    for (const surface of ['surface-0', 'surface-1', 'surface-2']) {
      expect(contrast(t['focus-ring'], t[surface]), `${theme}: focus-ring on ${surface}`).toBeGreaterThanOrEqual(3);
    }
    // Charts must be distinguishable from the card surface.
    for (const chart of ['chart-1', 'chart-2', 'chart-3', 'chart-4', 'chart-5', 'chart-6']) {
      expect(contrast(t[chart], t['surface-1']), `${theme}: ${chart} on surface-1`).toBeGreaterThanOrEqual(3);
    }
  });

  it.each(Object.keys(THEMES))('%s status triplets meet AA', (theme) => {
    const t = THEMED.get(theme)!;
    for (const status of ['success', 'warning', 'danger', 'info']) {
      expect(
        contrast(t[`${status}-fg`], t[`${status}-bg`]),
        `${theme}: ${status}-fg on ${status}-bg`,
      ).toBeGreaterThanOrEqual(4.5);
      // Badges tint the card surface — the fg must also hold on surface-1.
      expect(contrast(t[`${status}-fg`], t['surface-1']), `${theme}: ${status}-fg on surface-1`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it.each(Object.keys(THEMES))('%s on-accent meets 4.5:1 on accent', (theme) => {
    const t = THEMED.get(theme)!;
    expect(contrast(t['on-accent'], t['accent']), `${theme}: on-accent on accent`).toBeGreaterThanOrEqual(4.5);
    expect(contrast(t['on-accent'], t['accent-hover']), `${theme}: on-accent on accent-hover`).toBeGreaterThanOrEqual(4.5);
  });

  it.each(Object.keys(THEMES))('%s text-disabled stays legible (≥3:1 on surface-1)', (theme) => {
    const t = THEMED.get(theme)!;
    expect(contrast(t['text-disabled'], t['surface-1']), `${theme}: text-disabled on surface-1`).toBeGreaterThanOrEqual(3);
  });
});

// ---------------------------------------------------------------------------
// Raw-colour lint — component CSS must consume tokens, not literal colours.
// ---------------------------------------------------------------------------

/** Files allowed to contain colour literals, with the reason why. */
const CSS_ALLOWLIST: Record<string, string> = {
  'styles/tokens.css': 'the token definition file itself',
  // Track B file (reader/*); migration requested via REQUESTS-B so the
  // owner can rebase onto token v2 before this rule turns on for it.
};

/** Track C component scope for inline-style scanning (reader is Track B's). */
const TSX_ROOTS = ['components', 'views'];
const TSX_FILES = ['App.tsx'];
const TSX_ALLOWLIST: Record<string, string> = {
  'components/icons.tsx': 'fixed brand logo artwork (gradient app icon)',
};

const RAW_COLOUR = /#[0-9a-fA-F]{3,8}\b|\brgba?\(\s*\d/;
const CSS_FILES = [
  'app.css',
  'styles/views.css',
  'styles/job-engine.css',
  'styles/summary-quality.css',
  'styles/epub-reader.css',
];

function findRawColourLines(rel: string): string[] {
  const abs = path.join(SRC, rel);
  const lines = readFileSync(abs, 'utf-8').split('\n');
  const hits: string[] = [];
  lines.forEach((line, i) => {
    const withoutComments = line.replace(/\/\*[^*]*\*\//g, '');
    if (RAW_COLOUR.test(withoutComments)) hits.push(`${rel}:${i + 1}: ${line.trim()}`);
  });
  return hits;
}

function listFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...listFiles(full));
    else out.push(full);
  }
  return out;
}

describe('no raw colours outside token files', () => {
  it('component CSS consumes tokens only', () => {
    const violations: string[] = [];
    for (const rel of CSS_FILES) {
      if (CSS_ALLOWLIST[rel]) continue;
      violations.push(...findRawColourLines(rel));
    }
    expect(violations, violations.join('\n')).toEqual([]);
  });

  it('inline styles in Track C components consume tokens only', () => {
    const violations: string[] = [];
    const roots = [
      ...TSX_ROOTS.map((r) => path.join(SRC, r)),
      ...TSX_FILES.map((f) => path.join(SRC, f)),
    ];
    for (const root of roots) {
      const files = statSync(root).isDirectory() ? listFiles(root) : [root];
      for (const file of files) {
        if (!file.endsWith('.tsx')) continue;
        const rel = path.relative(SRC, file).replace(/\\/g, '/');
        if (TSX_ALLOWLIST[rel]) continue;
        violations.push(...findRawColourLines(rel));
      }
    }
    expect(violations, violations.join('\n')).toEqual([]);
  });
});
