"""Chapter splitting and opt-in batching (Phase 4, task 3).

Two independent mechanisms, both chapter-local:

* **Long chapters** are split at paragraph boundaries into parts, each part is
  summarized, then ONE merge pass combines only those parts into the chapter's
  summary. No other chapter ever enters the prompt.
* **Short chapters are packed** into a single message only when the user opted
  in per novel; every packed chapter gets its own ``<chapter index="N">``
  block and is parsed independently.

Everything here is pure text work — no repository, no browser.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence, Tuple

from contracts.entities import Chapter

#: A chapter longer than this gets the split/merge treatment by default.
DEFAULT_LONG_CHAPTER_CHARS = 12_000
#: Target size of one part after splitting (paragraph-aligned).
DEFAULT_PART_CHARS = 6_000
#: Opt-in batching: at most this many short chapters in one message…
DEFAULT_BATCH_MAX_CHAPTERS = 3
#: …and at most this many characters of chapter text in total.
DEFAULT_BATCH_MAX_CHARS = 5_000
#: A chapter considered "short" for packing.
SHORT_CHAPTER_MAX_CHARS = 2_500


def split_chapter_parts(text: str, part_chars: int = DEFAULT_PART_CHARS) -> list[str]:
    """Split chapter text at paragraph boundaries into ~``part_chars`` parts.

    Paragraphs (blank-line separated) are kept whole when possible; a single
    oversized paragraph is hard-split at sentence boundaries, then at spaces,
    so no part blows past the chat site's input limit. Returns ``[text]`` for
    a chapter already short enough, and ``[]`` for empty text.
    """
    body = (text or "").strip()
    if not body:
        return []
    if part_chars <= 0 or len(body) <= part_chars:
        return [body]

    parts: list[str] = []
    current: list[str] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        chunk = "\n\n".join(paragraph for paragraph in current if paragraph.strip()).strip()
        if chunk:
            parts.append(chunk)
        current = []
        current_len = 0

    for paragraph in body.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > part_chars:
            flush()
            parts.extend(_hard_split(paragraph, part_chars))
            continue
        extra = len(paragraph) + (2 if current else 0)
        if current and current_len + extra > part_chars:
            flush()
        current.append(paragraph)
        current_len += extra
    flush()
    return parts or [body]


def _hard_split(paragraph: str, part_chars: int) -> list[str]:
    pieces: list[str] = []
    rest = paragraph
    while len(rest) > part_chars:
        window = rest[:part_chars]
        cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
        if cut < part_chars // 2:
            cut = window.rfind(" ")
        if cut < part_chars // 2:
            cut = part_chars
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].lstrip()
    if rest.strip():
        pieces.append(rest.strip())
    return pieces


def needs_split(text: str, long_chapter_chars: int = DEFAULT_LONG_CHAPTER_CHARS) -> bool:
    return long_chapter_chars > 0 and len((text or "").strip()) > long_chapter_chars


def pack_short_chapters(
    chapters: Sequence[Chapter],
    *,
    enabled: bool,
    max_chapters: int = DEFAULT_BATCH_MAX_CHAPTERS,
    max_chars: int = DEFAULT_BATCH_MAX_CHARS,
    max_chapter_chars: int = SHORT_CHAPTER_MAX_CHARS,
) -> list[list[Chapter]]:
    """Group chapters into messages.

    Batching off (the default) → one chapter per group, exactly as before.
    Batching on → consecutive SHORT chapters are packed up to ``max_chapters``
    and ``max_chars``; a long chapter is never packed and flushes the group.
    """
    if not enabled or max_chapters <= 1:
        return [[chapter] for chapter in chapters]

    groups: list[list[Chapter]] = []
    current: list[Chapter] = []
    current_chars = 0
    for chapter in chapters:
        text = chapter.cleaned_text or ""
        if not text.strip():
            continue
        fits = (
            bool(current)
            and len(current) < max_chapters
            and len(text) <= max_chapter_chars
            and current_chars + len(text) <= max_chars
        )
        if fits:
            current.append(chapter)
            current_chars += len(text)
            continue
        if current:
            groups.append(current)
        if len(text) <= max_chapter_chars:
            current = [chapter]
            current_chars = len(text)
        else:
            groups.append([chapter])
            current = []
            current_chars = 0
    if current:
        groups.append(current)
    return groups


def build_batch_prompt(
    items: Iterable[Tuple[int, Optional[str], str]],
    *,
    language_name: str = "English",
    max_words: int = 90,
    directive: Optional[str] = None,
) -> str:
    """Prompt for packing several short chapters into one message.

    ``items`` — ``(index, title, text)`` per chapter, in reading order. Each
    reply block is delimited so the parser can attribute summaries correctly.

    ``directive`` — a resolved custom template (per-provider/novel preset).
    When given, it replaces the fixed style instruction (the per-chapter
    reply *shape* stays, so batches remain parseable). Single-chapter
    placeholders (``{text}``, ``{{chapter_text}}``) are stripped because the
    chapter bodies travel in their own blocks below.
    """
    chapters = []
    indexes = []
    for index, title, text in items:
        indexes.append(str(index))
        label = f' title="{title}"' if title else ""
        chapters.append(f'<chapter index="{index}"{label}>\n{text.strip()}\n</chapter>')

    style = ""
    if directive and directive.strip():
        style = (
            directive.replace("{{chapter_text}}", "")
            .replace("{text}", "")
            .strip()
        )
    if not style:
        style = (
            f"Each summary: 3-6 sentences (at most {max_words} words), only that "
            f"chapter's events, written in {language_name}. No preamble, no code "
            "fences."
        )

    return (
        "You summarize several SHORT chapters of one novel, each INDEPENDENTLY. "
        "Never mix events between chapters and never refer to another chapter "
        "inside a summary.\n\n"
        "For EACH chapter answer with exactly this shape, in order:\n"
        '<chapter index="N">\n<summary>\n...\n</summary>\n</chapter>\n\n'
        f"{style}\n\n"
        f"Chapters ({', '.join(indexes)}):\n\n" + "\n\n".join(chapters)
    )


def build_merge_prompt(
    chapter_index: int,
    chapter_title: Optional[str],
    part_summaries: Sequence[str],
    *,
    language_name: str = "English",
    output_contract: str = "",
) -> str:
    """Merge pass over ONLY the part-summaries of one chapter."""
    parts = "\n".join(
        f"<part index=\"{i}\">\n{summary.strip()}\n</part>"
        for i, summary in enumerate(part_summaries, start=1)
        if summary.strip()
    )
    title = f" — {chapter_title}" if chapter_title else ""
    return (
        f"Below are summaries of consecutive parts of ONE chapter "
        f"(chapter {chapter_index}{title}), in order.\n\n"
        "Merge them into a single summary of that chapter: keep the chronology, "
        "names and reveals, drop repetition, and do not add anything that is not "
        f"in the parts. Write in {language_name}.\n\n"
        f"{parts}\n\n"
        f"{output_contract or ''}"
    ).strip()
