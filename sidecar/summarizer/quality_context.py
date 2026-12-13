"""Loads the Phase-4 quality options for one summarization run.

A run resolves its options ONCE (novel settings + settings rows + preset
template overrides) so a run is deterministic even if the user edits Settings
while it runs. The next run picks up the new values.

Defaults preserve the previous build's behaviour: preset from
``summarizer.prompt_template`` (legacy aliases still work), the book's
language, glossary OFF, batching OFF, long-chapter splitting ON.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from summarizer.chunking import (
    DEFAULT_BATCH_MAX_CHAPTERS,
    DEFAULT_BATCH_MAX_CHARS,
    DEFAULT_LONG_CHAPTER_CHARS,
    DEFAULT_PART_CHARS,
)
from summarizer.glossary import build_glossary_prompt
from summarizer.prompt_presets import (
    PRESET_OVERRIDES_KEY,
    load_overrides,
    normalize_preset_id,
)
from summarizer.quality import DEFAULT_MAX_RATIO, DEFAULT_MIN_RATIO
from summarizer.prompts import CUSTOM_DEFAULT_DIRECTIVE


@dataclass
class QualityOptions:
    preset_id: str = "standard"
    language: str = "en"
    summary_length: str = "standard"
    glossary_enabled: bool = False
    glossary_block: str = ""
    preset_overrides: dict[str, str] = field(default_factory=dict)
    custom_directive: Optional[str] = None
    #: Verbatim template text when the resolved preset is a DB prompt preset
    #: (or the batcher was handed an explicit directive). When set, every
    #: rendering path — single, batched, and long-chapter parts — sends this
    #: template instead of the legacy preset rendering.
    resolved_template: Optional[str] = None
    resolved_preset_id: Optional[str] = None
    quality_retries: int = 2
    batching_enabled: bool = False
    batch_max_chapters: int = DEFAULT_BATCH_MAX_CHAPTERS
    batch_max_chars: int = DEFAULT_BATCH_MAX_CHARS
    split_long_chapters: bool = True
    long_chapter_chars: int = DEFAULT_LONG_CHAPTER_CHARS
    part_chars: int = DEFAULT_PART_CHARS
    min_ratio: float = DEFAULT_MIN_RATIO
    max_ratio: float = DEFAULT_MAX_RATIO
    validator_enabled: bool = True
    validator_check_empty: bool = True
    validator_check_error_markers: bool = True
    validator_check_echo: bool = True
    validator_check_length: bool = True
    validator_check_continue_stub: bool = True
    validator_check_language: bool = True

    @property
    def is_custom(self) -> bool:
        return self.preset_id == "custom" or self.resolved_template is not None


def _setting_int(repo: Any, key: str, default: int, low: int, high: int) -> int:
    try:
        raw = repo.get_setting(key)
        value = int(raw.value) if raw is not None else default
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _setting_float(repo: Any, key: str, default: float, low: float, high: float) -> float:
    try:
        raw = repo.get_setting(key)
        value = float(raw.value) if raw is not None else default
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _setting_str(repo: Any, key: str) -> Optional[str]:
    raw = repo.get_setting(key)
    if raw is None:
        return None
    value = (raw.value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    return value or None


def load_quality_options(
    repo: Any, novel_id: int, preset_override: Optional[str] = None
) -> QualityOptions:
    """Resolve the run options for ``novel_id`` (never raises).

    ``preset_override`` is a one-off job preset (regenerate with another
    preset) and wins over both the novel setting and the global setting.
    """
    quality = repo.get_novel_quality(novel_id) or {}
    novel = repo.get_novel(novel_id)

    # Settings is the only preset control surface: the per-novel preset
    # column is no longer read (owner decision — stale stored values used to
    # shadow the provider assignment). The job snapshot's resolved template
    # reaches this loader via the batcher's explicit directive, so the only
    # DB lookup left is for an explicit one-off ``preset_override``.
    preset_raw = preset_override or _setting_str(repo, "summarizer.prompt_template")
    resolved_template: Optional[str] = None
    resolved_preset_id: Optional[str] = None
    if isinstance(preset_override, str) and preset_override.strip() and preset_override.strip() != "default":
        try:
            from summarizer.prompt_resolver import lookup_preset

            row = lookup_preset(getattr(repo, "db_path", ""), preset_override.strip())
        except Exception:
            row = None
        if row is not None and (row.get("template") or "").strip():
            resolved_template = row["template"]
            resolved_preset_id = row["id"]
    try:
        preset_id = normalize_preset_id(preset_raw)
    except ValueError:
        preset_id = "standard"

    options = QualityOptions(
        preset_id=preset_id,
        language=(quality.get("output_language") or (novel.language if novel else None) or "en"),
        summary_length=(quality.get("summary_length") or "standard"),
        preset_overrides=load_overrides(_setting_str(repo, PRESET_OVERRIDES_KEY)),
        custom_directive=_setting_str(repo, "summarizer.custom_prompt") or CUSTOM_DEFAULT_DIRECTIVE,
        resolved_template=resolved_template,
        resolved_preset_id=resolved_preset_id,
        quality_retries=_setting_int(repo, "summarizer.quality_retries", 2, 0, 5),
        batching_enabled=bool(quality.get("batching_enabled")),
        split_long_chapters=bool(quality.get("split_long_chapters", 1)),
        batch_max_chapters=_setting_int(
            repo, "summarizer.batch_max_chapters", DEFAULT_BATCH_MAX_CHAPTERS, 1, 5
        ),
        batch_max_chars=_setting_int(
            repo, "summarizer.batch_max_chars", DEFAULT_BATCH_MAX_CHARS, 1000, 20000
        ),
        long_chapter_chars=_setting_int(
            repo, "summarizer.long_chapter_chars", DEFAULT_LONG_CHAPTER_CHARS, 2000, 60000
        ),
        part_chars=_setting_int(repo, "summarizer.part_chars", DEFAULT_PART_CHARS, 1000, 30000),
        min_ratio=_setting_float(repo, "summarizer.length_ratio_min", DEFAULT_MIN_RATIO, 0.0, 0.5),
        max_ratio=_setting_float(repo, "summarizer.length_ratio_max", DEFAULT_MAX_RATIO, 0.3, 1.0),
    )

    # Summary validator master toggle + per-rule overrides.
    raw_enabled = repo.get_setting("summarizer.validator_enabled")
    if raw_enabled is not None and raw_enabled.value is not None:
        try:
            import json as _json
            parsed_enabled = _json.loads(raw_enabled.value)
            if isinstance(parsed_enabled, bool):
                options.validator_enabled = parsed_enabled
        except Exception:
            pass
    raw_rules = repo.get_setting("summarizer.validator_rules")
    if raw_rules is not None and raw_rules.value:
        try:
            import json as _json
            rules = _json.loads(raw_rules.value)
            if isinstance(rules, dict):
                if isinstance(rules.get("check_empty"), bool):
                    options.validator_check_empty = rules["check_empty"]
                if isinstance(rules.get("check_error_markers"), bool):
                    options.validator_check_error_markers = rules["check_error_markers"]
                if isinstance(rules.get("check_echo"), bool):
                    options.validator_check_echo = rules["check_echo"]
                if isinstance(rules.get("check_length"), bool):
                    options.validator_check_length = rules["check_length"]
                if isinstance(rules.get("check_continue_stub"), bool):
                    options.validator_check_continue_stub = rules["check_continue_stub"]
                if isinstance(rules.get("check_language"), bool):
                    options.validator_check_language = rules["check_language"]
        except Exception:
            pass

    options.glossary_enabled = bool(quality.get("glossary_enabled"))
    if options.glossary_enabled:
        terms = list(repo.get_glossary(novel_id))
        # User-written terms first: their spelling is authoritative.
        terms.sort(key=lambda term: 0 if getattr(term, "user_defined", False) else 1)
        options.glossary_block = build_glossary_prompt(terms)
    return options
