"""Prompt templates for chapter summarization (B2).

Four templates ship; ``detailed_prose`` is the default. Every template
injects the glossary (consistency memory) at the top, exactly per the B2
spec:

    Known terms for this novel:
    - Character: Alice — the protagonist
    ...
    Summarize the following chapter ...

A template is a dict with a ``directive`` (the style instruction) — the
glossary block and chapter wrapper are shared. Adding a template is a dict
entry + ``PROMPT_TEMPLATES`` key; the Settings UI exposes the names.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from summarizer.glossary import build_glossary_prompt

#: Chapters longer than this are truncated before being placed in a prompt.
#: Free chat sites reject enormous inputs; the tail of a 50k-char chapter
#: rarely changes its summary. Overridable per call.
MAX_CHAPTER_CHARS = 20_000

_TRUNCATION_NOTE = "\n[... chapter text truncated by NovelSummary ...]"


PROMPT_TEMPLATES = {
    "detailed_prose": {
        "label": "Detailed prose",
        "directive": (
            "Summarize the following chapter in beautiful, readable prose. "
            "Focus on plot events, character development, and emotional beats. "
            "Do not copy the original text. Output only the summary."
        ),
    },
    "bullet_points": {
        "label": "Bullet points",
        "directive": (
            "Summarize the following chapter as a concise bullet list (5–10 bullets). "
            "Each bullet is one plot event, decision, or reveal, in order. "
            "Do not copy the original text. Output only the bullets."
        ),
    },
    "character_focused": {
        "label": "Character focused",
        "directive": (
            "Summarize the following chapter with emphasis on characters: who acts, "
            "who changes, relationships shifting, and what each character wants. "
            "Note any new named characters introduced. Do not copy the original text. "
            "Output only the summary."
        ),
    },
    "cliffhanger_aware": {
        "label": "Cliffhanger aware",
        "directive": (
            "Summarize the following chapter in readable prose, and end with one "
            "short line starting with 'Cliffhanger:' describing the unresolved hook "
            "the chapter ends on (write 'None' if the chapter closes cleanly). "
            "Do not copy the original text. Output only the summary."
        ),
    },
    # The custom directive itself travels via the ``summarizer.custom_prompt``
    # setting and reaches build_prompt as ``custom_directive`` — verbatim, no
    # glossary/length budget/heading, and the validator skips length+echo.
    "custom": {
        "label": "Custom (your own prompt)",
        "directive": "Summarize the following chapter.",
    },
}

DEFAULT_TEMPLATE = "detailed_prose"


def template_names() -> list[str]:
    """Valid ``prompt_template`` values (Settings UI + validation)."""
    return list(PROMPT_TEMPLATES)


def _glossary_block(glossary: Optional[Iterable[Any]]) -> str:
    block = build_glossary_prompt(glossary or [])
    return block + "\n\n" if block else ""


def _chapter_body(chapter_text: str) -> str:
    text = chapter_text or ""
    if len(text) > MAX_CHAPTER_CHARS:
        text = text[:MAX_CHAPTER_CHARS].rstrip() + _TRUNCATION_NOTE
    return text


#: Hard length budget appended to EVERY prompt. The validator rejects
#: summaries outside 80–2000 characters (``validator.MIN/MAX_SUMMARY_CHARS``);
#: long chapters otherwise tempt the model into 5-8k-char restatements that
#: fail validation and burn a chat attempt. Real runs: a stated 1800 landed
#: at 2215 on the longest chapter (models overshoot by ~20%), so the prompt
#: states 1500 to keep the overshoot inside the 2000 cap.
LENGTH_BUDGET = (
    "Hard requirement: your entire answer must be a single summary of at most "
    "1500 characters (about 200-250 words). Longer answers are discarded by "
    "the pipeline and waste the chapter's only attempt — stay within the budget."
)

#: Formatting guide appended to EVERY non-custom prompt. The pipeline captures
#: the chat's RENDERED formatting verbatim (headings, bold, lists) into the
#: exports, so structured answers read far better than wall-of-text ones.
FORMATTING_GUIDE = (
    "Formatting: use rich structure for readability — bold for key names "
    "and terms, short section headings where natural, bullet lists for "
    "event sequences. Keep it clean prose, no preamble, no meta commentary."
)


#: The custom template's directive comes verbatim from the
#: ``summarizer.custom_prompt`` setting — no glossary, no length budget, no
#: chapter heading, nothing added. Custom runs also skip the length/echo
#: validation rules (see ``validator.validate_summary``), so a custom style
#: really is just the user's prompt against the chapter text.
CUSTOM_TEMPLATE = "custom"

#: Fallback directive when ``summarizer.custom_prompt`` is empty/unset.
CUSTOM_DEFAULT_DIRECTIVE = (
    "Summarize important parts only in detailed Chronological order in a list "
    "format with no sub heading in the middle:"
)


def build_prompt(
    template: str,
    chapter_title: Optional[str],
    chapter_text: str,
    glossary: Optional[Iterable[Any]] = None,
    *,
    custom_directive: Optional[str] = None,
    novel_title: str = "",
    chapter_index: Optional[int] = None,
    language: Optional[str] = None,
    length_target: Optional[str] = None,
) -> str:
    """Assemble the full prompt sent to the AI chat for one chapter.

    Layout (glossary first, per the B2 spec)::

        Known terms for this novel:
        - Character: Alice — the protagonist

        <directive>

        Chapter: <title>

        <chapter text>

    Raises ``KeyError`` for an unknown template name — callers validate via
    :func:`template_names` first.
    """
    if (
        template == CUSTOM_TEMPLATE
        or template not in PROMPT_TEMPLATES
        or (custom_directive and custom_directive.strip())
    ):
        # Verbatim user prompt / Settings custom preset against the chapter body.
        directive = (custom_directive or "").strip() or CUSTOM_DEFAULT_DIRECTIVE
        body = _chapter_body(chapter_text)
        title_str = chapter_title or (f"Chapter {chapter_index}" if chapter_index is not None else "")
        index_str = str(chapter_index) if chapter_index is not None else ""
        has_inline_text = "{{chapter_text}}" in directive or "{text}" in directive
        rendered = (
            directive.replace("{{novel_title}}", novel_title or "")
            .replace("{{chapter_title}}", title_str)
            .replace("{{chapter_index}}", index_str)
            .replace("{{chapter_text}}", body)
            .replace("{novel}", novel_title or "")
            .replace("{title}", title_str)
            .replace("{index}", index_str)
            .replace("{text}", body)
            .replace("{language}", language or "en")
            .replace("{length_target}", length_target or "")
        )
        if has_inline_text:
            return rendered.strip() + "\n"
        return f"{rendered.strip()}\n\n{body}\n"
    spec = PROMPT_TEMPLATES[template]
    parts: list[str] = [_glossary_block(glossary)]
    parts.append(spec["directive"])
    if chapter_title:
        parts.append(f"\nChapter: {chapter_title}")
    parts.append(_chapter_body(chapter_text))
    return "\n".join(parts).strip() + "\n"
