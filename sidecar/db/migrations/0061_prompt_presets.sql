-- Task 5 (Round 3): Unlimited custom prompt presets + per-provider preset mapping.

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

-- Migrate any stored 'auto' preset value to a concrete preset ('concise').
UPDATE jobs SET prompt_preset = NULL WHERE prompt_preset = 'auto';
