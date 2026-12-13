/**
 * Client-side helpers for the preset editor (pure, unit-tested).
 *
 * The sidecar is the authority on template validity; these helpers only give
 * the editor immediate feedback and keep the preview panel honest about the
 * automatic chapter-body append.
 */

export const PRESET_VARIABLES = [
  'title',
  'index',
  'text',
  'novel',
  'language',
  'length_target',
] as const;

export interface TemplateCheck {
  ok: boolean;
  warnings: string[];
  unknownVariables: string[];
}

/** Mirror of `prompt_presets.validate_template` for live editor feedback. */
export function checkTemplateDraft(template: string): TemplateCheck {
  const unknown = new Set<string>();
  const matches = template.matchAll(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g);
  for (const match of matches) {
    if (!(PRESET_VARIABLES as readonly string[]).includes(match[1])) {
      unknown.add(match[1]);
    }
  }
  const warnings: string[] = [];
  if (!template.trim()) warnings.push('The template is empty.');
  if (!template.includes('{text}')) {
    warnings.push('The chapter body is appended automatically (no {text} placeholder).');
  }
  if (!template.includes('{index}') && !template.includes('{title}')) {
    warnings.push('Add {index} or {title} so the AI knows which chapter it is summarizing.');
  }
  return {
    ok: template.trim().length > 0 && unknown.size === 0,
    warnings,
    unknownVariables: [...unknown],
  };
}

/** "brief · 12 chapters · 👍 3 👎 1 · 62%" for the stats list. */
export function formatPresetStat(row: {
  label: string;
  chapters: number;
  up: number;
  down: number;
  score: number;
}): string {
  const votes = row.up + row.down;
  const score = votes === 0 ? 'no votes yet' : `${Math.round(row.score * 100)}%`;
  return `${row.label} · ${row.chapters} chapter${row.chapters === 1 ? '' : 's'} · 👍 ${row.up} 👎 ${row.down} · ${score}`;
}

/** Newest first, with the live version pinned above stored history. */
export function summarizeCompare(currentText: string | null, versionText: string): {
  current: string;
  version: string;
  identical: boolean;
} {
  const current = (currentText ?? '').trim();
  const version = versionText.trim();
  return { current, version, identical: current === version };
}
