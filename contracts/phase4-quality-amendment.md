# Phase 4 quality amendment — additive only

Phase 4 adds prompt presets, a stored summary-version history, per-novel quality
settings and an optional glossary. Everything here is **additive**: no frozen route,
model, error code or column changes meaning.

## Models (`entities.py` / `entities.ts`)

| Model | Purpose |
| --- | --- |
| `SummaryPreset` | `id`, `label`, `description`, `template`, `customized` |
| `SummaryPresetsResponse` | presets, default id, variables, `output_contract` |
| `UpdatePresetRequest` | `{ template }`; empty resets to the built-in |
| `PresetPreviewRequest` / `PresetPreviewResponse` | render a template without sending it |
| `PresetStat` / `PresetStatsResponse` | local 👍/👎 counts per preset |
| `NovelQualitySettings` / `UpdateNovelQualitySettingsRequest` | preset, language, length, glossary/batching/split switches |
| `SummaryVersion` / `SummaryVersionsResponse` | stored arbitrary versions with `source` and `rating` |
| `RegenerateSummaryRequest` | either `preset_id` (queue a job) or `restore_version` (instant) |
| `RegenerateSummaryResponse` | `job` / `chapter` / `restored` / `detail` |
| `SummaryFeedbackRequest` | `rating` (-1, 0, 1) |
| `UserGlossaryTermRequest` / `GlossaryTermsResponse` | user glossary CRUD |
| `GlossaryTerm.user_defined` | new flag; auto-extracted rows keep `false` |
| `Job.prompt_preset` | the preset a job was created with |

`Chapter.quality_flag` already existed in the frozen vocabulary; Phase 4 only fills it
with the stable codes (`wrong_chapter:`, `instruction_summary:`, `continue_stub:`,
`language_mismatch:`, `summary_too_short`, `summary_too_long`) while
`error_code` stays one of `EXTRACT_EMPTY` / `VALIDATION_LENGTH` /
`VALIDATION_ERROR_MARKER`.

## Routes (all new)

```
GET    /api/prompts/presets
PUT    /api/prompts/presets/{id}
POST   /api/prompts/preview
GET    /api/prompts/stats

GET    /api/novels/{novel_id}/quality
PUT    /api/novels/{novel_id}/quality
GET    /api/novels/{novel_id}/glossary
PUT    /api/novels/{novel_id}/glossary
DELETE /api/novels/{novel_id}/glossary/{term}

GET    /api/summaries/chapters/{chapter_id}/versions
POST   /api/summaries/chapters/{chapter_id}/regenerate
POST   /api/summaries/chapters/{chapter_id}/feedback
```

The `/api/summaries/chapters/...` prefix is deliberate: the reader router registers
`/api/chapters/{novel_id}/{chapter_index}` first and shadows anything under
`/api/chapters/`. The reader-facing routes are untouched.

## Schema

`0009_summary_quality.sql` adds columns on `novels` (all defaulted), a
`summary_versions` table and indexes, `glossary.user_defined`, and `jobs.prompt_preset`.
Defaults reproduce pre-Phase-4 behaviour (`glossary_enabled = 0`,
`batching_enabled = 0`, `split_long_chapters = 1`, preset `standard`), so upgrading an
old database changes no output until the user opts in.

## Compatibility notes

- `summarizer.prompt_template` is still accepted; legacy values map to the new presets.
- `summarizer.quality_retries` is a new setting (0–5, default 2).
- No route, field or error code was removed or repurposed; existing clients keep
  working and simply never see the new fields.
