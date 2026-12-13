-- Per-provider prompt-preset mapping hygiene (fix: provider prompt preset
-- silently ignored). Idempotent and non-destructive:
--   * ensure the 0061 tables exist on trimmed/partial fixtures;
--   * clear mappings whose prompt preset no longer exists (they resolved to
--     the global default at runtime anyway) — only when prompt_presets has
--     rows, so a never-seeded database cannot null valid built-in mappings
--     (builtins are seeded lazily by the presets router).
CREATE TABLE IF NOT EXISTS prompt_presets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    template TEXT NOT NULL,
    output_contract TEXT NOT NULL DEFAULT '',
    default_language TEXT NOT NULL DEFAULT 'en',
    default_length TEXT NOT NULL DEFAULT 'standard',
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_builtin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS provider_preset_mappings (
    provider_id TEXT PRIMARY KEY,
    preset_id TEXT,
    response_parser_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

UPDATE provider_preset_mappings
SET preset_id = NULL
WHERE preset_id IS NOT NULL
  AND EXISTS (SELECT 1 FROM prompt_presets)
  AND preset_id NOT IN (SELECT id FROM prompt_presets);
