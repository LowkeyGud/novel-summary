"""Internal helpers shared by the EPUB/PDF/TXT exporters (not public API).

Keeps content decisions in ONE place so the three formats stay consistent:

* ``COVER_LABEL`` — the fixed typographic-cover label.
* ``chapter_display_title`` — "Chapter N: Title" (or bare "Chapter N").
* ``format_chapter_heading`` — the user-template-driven variant (options).
* ``paragraph_css_overrides`` — typography rules for the format options.
* ``split_paragraphs`` — body text -> paragraphs (blank-line separated).
* template readers for ``templates/chapter.css`` and ``templates/cover.html``.

All text that reaches HTML is escaped by the callers (``html.escape``) —
these helpers deal in raw text only.
"""

from __future__ import annotations
import re
from string import Template
from pathlib import Path

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

COVER_LABEL = "Chapter Summaries"


def chapter_display_title(index: int, title: str | None) -> str:
    return f"Chapter {index}: {title}" if title else f"Chapter {index}"


def format_chapter_heading(
    index: int,
    title: str | None,
    template: str = "Chapter {index}: {title}",
    include_numbers: bool = True,
) -> str:
    """Render the user's chapter-heading template.

    Placeholders are substituted with plain ``str.replace`` (never
    ``str.format`` — literal braces in a user template must survive).
    With ``include_numbers`` off, ``{index}`` collapses to "" and leftover
    separators are trimmed, so ``"Chapter {index}: {title}"`` degrades to
    just the title.
    """
    rendered = template if template.strip() else "Chapter {index}: {title}"
    if include_numbers:
        rendered = rendered.replace("{index}", str(index))
    else:
        rendered = rendered.replace("{index}", "")
        rendered = re.sub(r"(?i)\bchapter\b\s*[:\-–]?\s*(?=$|[:\-–])", "", rendered)
        rendered = re.sub(r"^\s*[:\-–]\s*", "", rendered)
    rendered = rendered.replace("{title}", title or "Untitled")
    rendered = re.sub(r"\s{2,}", " ", rendered).strip()
    return rendered or f"Chapter {index}"


def paragraph_css_overrides(
    font_family: str = "serif",
    font_size_pt: int = 11,
    paragraph_style: str = "spaced",
    drop_cap: bool = False,
) -> str:
    """Typographic overrides appended AFTER the shared chapter.css.

    Later rules win the cascade, so these override the template defaults.
    ``drop_cap`` is OFF by default (the large first letter was removed) and
    only re-added when the user explicitly enables it.
    """
    stack = (
        "Georgia, 'Times New Roman', serif"
        if font_family == "serif"
        else "'Segoe UI', system-ui, Arial, sans-serif"
    )
    rules = [
        "/* --- user format options (appended; overrides the shared sheet) --- */",
        "body {",
        f"  font-family: {stack};",
        f"  font-size: {max(6, int(font_size_pt))}pt;",
        "}",
    ]
    if paragraph_style == "indent":
        rules += [
            "p { margin: 0; }",
            "p + p { text-indent: 1.6em; margin-top: 0.35em; }",
        ]
    if drop_cap:
        rules += [
            "h2 + p::first-letter {",
            "  float: left;",
            "  font-size: 2.9em;",
            "  line-height: 0.85;",
            "  padding-right: 0.08em;",
            "  padding-top: 0.05em;",
            "  font-weight: bold;",
            "  color: #3a3a3a;",
            "}",
        ]
    return "\n".join(rules) + "\n"


def split_paragraphs(body: str) -> list[str]:
    """Split chapter body text into paragraphs on blank lines.

    Chapters scraped before the cleaner promoted single newlines store
    paragraphs separated by ONE newline; when a body has no blank-line
    breaks at all, fall back to single-newline splitting so old chapters
    still export with paragraph formatting.
    """
    if "\n\n" not in body and "\n" in body:
        body = re.sub(r"(?<!\n)\n(?!\n)", "\n\n", body)
    return [part.strip() for part in body.split("\n\n") if part.strip()]


def read_chapter_css() -> str:
    """The shared content stylesheet (templates/chapter.css)."""
    return (_TEMPLATES_DIR / "chapter.css").read_text(encoding="utf-8")


def read_cover_template() -> Template:
    """The typographic-cover body fragment (templates/cover.html)."""
    return Template((_TEMPLATES_DIR / "cover.html").read_text(encoding="utf-8"))
