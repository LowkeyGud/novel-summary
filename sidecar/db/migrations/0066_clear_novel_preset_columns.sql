-- Settings is the only prompt-preset control surface (per-provider mapping
-- in Settings -> Providers). Per-novel preset columns are retired: clear any
-- stored values so they can never shadow the provider assignment again.
-- Applied via _clear_novel_preset_columns_guarded (partial-fixture safe).
UPDATE novels SET prompt_preset = NULL WHERE prompt_preset IS NOT NULL;
UPDATE novels SET default_preset_id = NULL WHERE default_preset_id IS NOT NULL;
