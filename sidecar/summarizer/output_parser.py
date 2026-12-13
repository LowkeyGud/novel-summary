"""Tolerant parser for the strict delimited output contract (Phase 4).

The AI sites are free chat UIs: they chat. The parser therefore accepts

* the happy path (``<summary>…</summary>`` plus optional companion blocks),
* partial output (an opening tag with no closing tag, or blocks in another
  order, or a missing summary tag entirely — the whole answer becomes the
  summary),
* chatty output (a "Here is the summary:" line, markdown code fences, prose
  before the first tag),
* leftover markers (``</summary>`` inside the summary, stray ``<characters>``).

Failures that must be *rejected* (refusals, instruction echoes, "continue"
stubs, wrong chapter) are decided by ``summarizer.quality`` on the parsed
text — the parser itself never rejects, it only extracts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from contracts.entities import SummarySections

SECTION_NAMES = ("summary", "key_events", "characters", "cliffhanger")

_OPEN_RE = {
    name: re.compile(rf"<{name}\b[^>]*>", re.IGNORECASE) for name in SECTION_NAMES
}
_CLOSE_RE = {
    name: re.compile(rf"</{name}\s*>", re.IGNORECASE) for name in SECTION_NAMES
}
_ANY_OPEN_RE = re.compile(r"<(" + "|".join(SECTION_NAMES) + r")\b[^>]*>", re.IGNORECASE)
_CHAPTER_OPEN_RE = re.compile(r"<chapter\b[^>]*\bindex\s*=\s*[\"']?(\d+)[\"']?[^>]*>", re.IGNORECASE)
_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*$", re.MULTILINE)
_PREAMBLE_RE = re.compile(
    r"^\s*(?:here(?:'s| is)\s+(?:the|my|your)?\s*\w*(?:\s*\w+)?|sure[,:!]?|of course[,:!]?)\s*[:\-–—]\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_BULLET_RE = re.compile(r"^\s*(?:[-*•–]|\d+[.)])\s+")
_NONE_WORDS = {"none", "none.", "n/a", "na", "nothing", "no cliffhanger", "-"}

#: An HTML summary section's trailing/leading wrappers to strip.
_HTML_MARKER_TOKENS = [
    "<summary>",
    "</summary>",
    "&lt;summary&gt;",
    "&lt;/summary&gt;",
    "<key_events>",
    "</key_events>",
    "&lt;key_events&gt;",
    "&lt;/key_events&gt;",
    "<characters>",
    "</characters>",
    "&lt;characters&gt;",
    "&lt;/characters&gt;",
    "<cliffhanger>",
    "</cliffhanger>",
    "&lt;cliffhanger&gt;",
    "&lt;/cliffhanger&gt;",
]


@dataclass
class ParsedSummary:
    """Result of parsing one chapter's reply."""

    summary_text: str = ""
    sections: SummarySections = field(default_factory=SummarySections)
    warnings: list[str] = field(default_factory=list)
    had_delimiters: bool = False


def _strip_fences(text: str) -> str:
    return _FENCE_RE.sub("", text).replace("```", "")


def _strip_preamble(text: str) -> str:
    return _PREAMBLE_RE.sub("", text, count=1).lstrip()


def _split_lines(block: str) -> list[str]:
    lines = []
    for raw in block.splitlines():
        line = _BULLET_RE.sub("", raw).strip()
        if line:
            lines.append(line)
    return lines


def _section_block(text: str, name: str) -> Optional[str]:
    """Content of one section, tolerant of a missing closing tag."""
    open_match = _OPEN_RE[name].search(text)
    if open_match is None:
        return None
    start = open_match.end()
    close_match = _CLOSE_RE[name].search(text, start)
    if close_match is not None:
        return text[start : close_match.start()]
    # No closing tag: stop at the next section's opening tag (if any).
    next_open = None
    for other in SECTION_NAMES:
        if other == name:
            continue
        match = _OPEN_RE[other].search(text, start)
        if match is not None and (next_open is None or match.start() < next_open.start()):
            next_open = match
    end = next_open.start() if next_open is not None else len(text)
    return text[start:end]


def _clean_summary(text: str) -> str:
    text = _strip_fences(text)
    # Remove any wrapper leftovers that survived the cut.
    text = re.sub(r"</?(?:summary|key_events|characters|cliffhanger)\b[^>]*>", "", text, flags=re.IGNORECASE)
    lines = [line.rstrip() for line in text.strip().splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines).strip()


def parse_summary(raw: str) -> ParsedSummary:
    """Parse one reply into summary text + optional sections. Never raises."""
    result = ParsedSummary()
    if not raw or not raw.strip():
        result.warnings.append("empty_response")
        return result

    text = _strip_fences(raw).strip()
    has_summary_tag = _OPEN_RE["summary"].search(text) is not None
    result.had_delimiters = has_summary_tag
    if has_summary_tag:
        block = _section_block(text, "summary") or ""
        summary_text = _clean_summary(block)
    else:
        # No delimiters at all: take everything, minus obvious chat preamble.
        summary_text = _clean_summary(_strip_preamble(text))
        result.warnings.append("no_delimiters")

    if not summary_text:
        result.warnings.append("empty_summary")

    events_block = _section_block(text, "key_events")
    if events_block is not None:
        result.sections.key_events = _split_lines(_clean_summary(events_block))

    characters_block = _section_block(text, "characters")
    if characters_block is not None:
        result.sections.characters = _split_lines(_clean_summary(characters_block))

    cliff_block = _section_block(text, "cliffhanger")
    if cliff_block is not None:
        cliff = " ".join(_split_lines(_clean_summary(cliff_block))).strip()
        if cliff and cliff.casefold() not in _NONE_WORDS:
            result.sections.cliffhanger = cliff

    result.summary_text = summary_text
    return result


def parse_batch_summary(raw: str) -> dict[int, ParsedSummary]:
    """Parse an opt-in batched reply into ``{chapter_index: ParsedSummary}``.

    Chapters are delimited by ``<chapter index="N">…</chapter>``; a chapter
    without a closing tag runs until the next opening tag. Anything outside
    chapter blocks is ignored (chat preamble).
    """
    if not raw or not raw.strip():
        return {}
    text = _strip_fences(raw)
    matches = list(_CHAPTER_OPEN_RE.finditer(text))
    results: dict[int, ParsedSummary] = {}
    for position, match in enumerate(matches):
        index = int(match.group(1))
        end = matches[position + 1].start() if position + 1 < len(matches) else len(text)
        block = text[match.end() : end]
        block = re.sub(r"</chapter\s*>", "", block, flags=re.IGNORECASE)
        results[index] = parse_summary(block)
    return results


def extract_summary_html(html: str) -> str:
    """Cut the rendered HTML down to the ``<summary>`` section.

    The rich capture is sanitized HTML of the whole chat bubble, so the
    delimiters are usually escaped text (``&lt;summary&gt;``) around real
    markup. Keeping only the summary section preserves the formatting of the
    summary itself while dropping the companion blocks from exports/reader.
    Without markers the whole HTML is returned unchanged.
    """
    if not html or not html.strip():
        return ""
    lower = html.lower()
    start_index = -1
    start_token_len = 0
    for token in ("<summary>", "&lt;summary&gt;", "<summary"):
        found = lower.find(token)
        if found != -1 and (start_index == -1 or found < start_index):
            start_index = found
            start_token_len = len(token)
    if start_index == -1:
        return html

    start = start_index + start_token_len
    if start_token_len == len("<summary"):  # opening tag with attributes
        close = html.find(">", start)
        start = close + 1 if close != -1 else start

    end = len(html)
    for token in (
        "</summary>",
        "&lt;/summary&gt;",
        "<key_events",
        "&lt;key_events",
        "<characters",
        "&lt;characters",
        "<cliffhanger",
        "&lt;cliffhanger",
    ):
        found = lower.find(token, start)
        if found != -1:
            end = min(end, found)
    segment = html[start:end].strip()
    for marker in _HTML_MARKER_TOKENS:
        segment = segment.replace(marker, "")
        segment = segment.replace(marker.title(), "")
    segment = re.sub(r"</?(?:summary|key_events|characters|cliffhanger)\b[^>]*>", "", segment, flags=re.IGNORECASE)
    return segment.strip() or html
