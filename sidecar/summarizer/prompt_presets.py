"""Named summary presets and the strict output contract (Phase 4).

Seven built-ins ship, each a small template using render variables
(``{title}``, ``{index}``, ``{text}`` plus ``{novel}``, ``{language}`` and
``{length_target}``). The chapter body is appended automatically when a
template does not place ``{text}`` itself, so a template only has to describe
the STYLE.

Every preset appends :data:`OUTPUT_CONTRACT`, which asks for delimiters
(``<summary>`` plus optional ``<key_events>``/``<characters>``/
``<cliffhanger>``). Parsing them tolerantly is
``summarizer.output_parser``; validating the result is ``summarizer.quality``.

Templates are user-editable (Settings → Summary presets). User edits live in
the ``prompts.preset_overrides`` settings row as a JSON object, so no schema
change is needed and resetting a preset is deleting its key.

Hard rule (unchanged): each prompt contains ONLY the current chapter's text.
Nothing here ever receives or injects previous chapters.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from summarizer.prompts import MAX_CHAPTER_CHARS

#: Render variables a template may use.
PRESET_VARIABLES = [
    "title",
    "index",
    "text",
    "novel",
    "language",
    "length_target",
]

#: Settings key holding user template customizations: {"id": "template"}.
PRESET_OVERRIDES_KEY = "prompts.preset_overrides"

DEFAULT_PRESET = "default"

DEFAULT_PROMPT_TEXT = (
    "Summarize important parts only in detailed Chronological order in a list "
    "format with no sub heading in the middle:"
)

_KNOWN_VAR_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")

LANGUAGE_NAMES = {
    "en": "English",
    "zh": "Chinese (Simplified)",
    "zh-hant": "Chinese (Traditional)",
    "ja": "Japanese",
    "ko": "Korean",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "ru": "Russian",
    "it": "Italian",
}


@dataclass(frozen=True)
class PresetSpec:
    """One built-in preset definition."""

    id: str
    label: str
    description: str
    template: str
    length_target: str
    strict_contract: bool = True


PRESETS: dict[str, PresetSpec] = {
    "default": PresetSpec(
        id="default",
        label="Default",
        description="Default chronological list summary.",
        template=DEFAULT_PROMPT_TEXT,
        length_target="",
        strict_contract=False,
    )
}

#: Old ``summarizer.prompt_template`` values still accepted everywhere.
LEGACY_TEMPLATE_ALIASES = {
    "detailed_prose": "default",
    "bullet_points": "default",
    "character_focused": "default",
    "cliffhanger_aware": "default",
    "brief": "default",
    "standard": "default",
    "detailed": "default",
    "plot_beats": "default",
    "recap_returning": "default",
    "spoiler_light": "default",
    "custom": "default",
}

#: Per-novel length override → phrase used for ``{length_target}``.
LENGTH_TARGET_OVERRIDES = {
    "brief": "3-5 sentences",
    "standard": "",  # use the preset's own target
    "detailed": "280-360 words",
}

OUTPUT_CONTRACT = ""

#: Hard length cap preserved from the frozen validator (80-2000 chars).
HARD_LENGTH_NOTE = ""


class PresetError(ValueError):
    """Invalid preset id or template (mapped to HTTP 422 by the API)."""


@dataclass
class RenderedPrompt:
    preset_id: str
    prompt: str
    warnings: list[str] = field(default_factory=list)


def normalize_preset_id(value: Optional[str]) -> str:
    """Resolve a preset id, accepting legacy ``prompt_template`` values."""
    if not value:
        return DEFAULT_PRESET
    key = value.strip()
    if key in PRESETS:
        return key
    if key in LEGACY_TEMPLATE_ALIASES:
        return LEGACY_TEMPLATE_ALIASES[key]
    raise PresetError(f"unknown preset: {value}")


def validate_template(template: str) -> None:
    """Reject empty templates or unknown ``{variables}`` (raises PresetError)."""
    text = (template or "").strip()
    if not text:
        raise PresetError("template must not be empty")
    if len(text) > 8000:
        raise PresetError("template must be at most 8000 characters")
    unknown = sorted({name for name in _KNOWN_VAR_RE.findall(text) if name not in PRESET_VARIABLES})
    if unknown:
        raise PresetError(
            "unknown template variable(s): " + ", ".join("{" + n + "}" for n in unknown)
            + "; available: " + ", ".join("{" + n + "}" for n in PRESET_VARIABLES)
        )


def language_name(code: Optional[str]) -> str:
    key = (code or "en").strip().lower()
    return LANGUAGE_NAMES.get(key, code or "English")


def load_overrides(raw_setting: Optional[str]) -> dict[str, str]:
    """Parse the JSON override map; a corrupt value means "no overrides"."""
    if not raw_setting:
        return {}
    try:
        data = json.loads(raw_setting)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v.strip()}


def dump_overrides(overrides: dict[str, str]) -> str:
    return json.dumps(overrides, ensure_ascii=False, sort_keys=True)


def preset_template(preset_id: str, overrides: Optional[dict[str, str]] = None) -> str:
    spec = PRESETS[preset_id]
    if overrides and overrides.get(preset_id):
        validate_template(overrides[preset_id])
        return overrides[preset_id]
    return spec.template


def preset_catalog(overrides: Optional[dict[str, str]] = None) -> list[dict]:
    """Preset rows for ``GET /api/prompts/presets`` (built-ins first)."""
    rows: list[dict] = []
    for spec in PRESETS.values():
        customized = bool(overrides and overrides.get(spec.id))
        rows.append(
            {
                "id": spec.id,
                "label": spec.label,
                "description": spec.description,
                "template": preset_template(spec.id, overrides),
                "length_target": spec.length_target,
                "builtin": True,
                "customized": customized,
            }
        )
    return rows


def _render_template(template: str, values: dict[str, str]) -> str:
    """Substitute known ``{variables}`` only — user braces stay literal."""
    out = template
    for name in PRESET_VARIABLES:
        out = out.replace("{" + name + "}", values.get(name, ""))
    return out


def render_prompt(
    preset_id: str,
    *,
    chapter_title: Optional[str],
    chapter_index: int,
    chapter_text: str,
    novel_title: str = "",
    language: str = "en",
    summary_length: Optional[str] = None,
    glossary_block: str = "",
    template: Optional[str] = None,
    overrides: Optional[dict[str, str]] = None,
    instructions: Optional[str] = None,
    enforce_contract: bool = True,
) -> RenderedPrompt:
    """Render the full prompt for ONE chapter.

    Layout: glossary (only when the novel enables it) → preset template →
    output contract → chapter body (only when the template did not place
    ``{text}``) → optional extra instruction. The prompt never contains text
    from any other chapter.
    """
    preset = normalize_preset_id(preset_id)
    template_text = template if template is not None else preset_template(preset, overrides)
    validate_template(template_text)

    spec = PRESETS[preset]
    length_target = (LENGTH_TARGET_OVERRIDES.get(summary_length or "standard") or spec.length_target)
    body = chapter_text or ""
    warnings: list[str] = []
    if len(body) > MAX_CHAPTER_CHARS:
        body = body[:MAX_CHAPTER_CHARS].rstrip()
        warnings.append("chapter text truncated for the prompt")

    values = {
        "title": chapter_title or f"Chapter {chapter_index}",
        "index": str(chapter_index),
        "text": body,
        "novel": novel_title or "",
        "language": language_name(language),
        "length_target": length_target or "a short paragraph",
    }
    rendered = _render_template(template_text, values).strip()

    parts: list[str] = []
    if glossary_block.strip():
        parts.append(glossary_block.strip())
    parts.append(rendered)
    if enforce_contract:
        parts.append(OUTPUT_CONTRACT)
        if spec.length_target:
            parts.append(HARD_LENGTH_NOTE)
    if "{text}" not in template_text:
        parts.append("Chapter text:\n\n" + body)
    if instructions and instructions.strip():
        # Reader's extra instruction for a one-off regeneration. It cannot
        # reference other chapters — the body above is the only story text.
        parts.append("Extra instruction for this one summary: " + instructions.strip())
    return RenderedPrompt(
        preset_id=preset,
        prompt="\n\n".join(part for part in parts if part).strip() + "\n",
        warnings=warnings,
    )
