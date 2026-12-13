"""Single-file Markdown exporter — Phase 7 Export v2.

Generates a portable, clean Markdown (.md) document with:
* Title and author header
* Optional Table of Contents with Markdown anchor links and volume grouping
* Formatted chapter headings and body
* Support for BOTH mode (summary + original sections per chapter)
* Reader highlights and notes formatting
* Streaming directly to disk via buffered writer (O(1) memory per chapter)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Sequence

from contracts.entities import Novel
from exporter._common import format_chapter_heading
from exporter.options import MarkdownFormatOptions


def _anchor_slug(text: str) -> str:
    """Generate a GitHub/CommonMark-compatible heading anchor slug."""
    slug = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    return re.sub(r"[-\s]+", "-", slug)


def export_markdown(
    novel: Novel,
    job_id: int,
    chapters: Sequence[Any] | Iterable[Any],
    output_path: Path,
    options: MarkdownFormatOptions | None = None,
) -> Path:
    """Write ``chapters`` as a clean, single-file UTF-8 Markdown document."""
    opts = options or MarkdownFormatOptions()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # In case chapters is a generator, convert to list if TOC is requested
    chapter_list = list(chapters) if isinstance(chapters, (list, tuple)) else list(chapters)

    def heading(chapter: Any) -> str:
        return format_chapter_heading(
            chapter.index,
            chapter.title,
            opts.chapter_heading_template,
            include_numbers=opts.include_chapter_numbers,
        )

    separator = f"\n\n{opts.separator.strip() or '---'}\n\n"

    with open(output_path, "w", encoding="utf-8", newline="\n") as handle:
        # Title header
        if opts.include_title_header:
            handle.write(f"# {novel.title}\n\n")
            handle.write(f"by **{novel.author or 'Unknown'}**\n\n")

        # Table of contents
        if opts.include_toc and chapter_list:
            handle.write("## Contents\n\n")
            current_vol = None
            for chapter in chapter_list:
                vol = getattr(chapter, "volume", None)
                if vol and vol != current_vol:
                    current_vol = vol
                    handle.write(f"\n### {vol}\n\n")

                disp_heading = heading(chapter)
                anchor = f"chapter-{chapter.index}"
                handle.write(f"- [{disp_heading}](#{anchor})\n")
            handle.write("\n---\n\n")

        # Chapters
        for i, chapter in enumerate(chapter_list):
            if i > 0 and not opts.include_toc and not opts.include_title_header and i == 1:
                pass

            disp_heading = heading(chapter)
            handle.write(f'<a id="chapter-{chapter.index}"></a>\n\n')
            handle.write(f"## {disp_heading}\n\n")

            # Check if chapter has separate summary and original text (BOTH mode)
            summary_text = getattr(chapter, "summary", None)
            original_text = getattr(chapter, "original", None)
            if summary_text and original_text:
                handle.write("### Summary\n\n")
                handle.write(summary_text.strip() + "\n\n")
                handle.write("### Original\n\n")
                handle.write(original_text.strip() + "\n\n")
            else:
                handle.write(chapter.body.strip() + "\n\n")

            # Annotations (highlights and notes)
            annotations = getattr(chapter, "annotations", None)
            if annotations:
                handle.write("> **Notes & Highlights:**\n")
                for a in annotations:
                    kind = a.get("kind", "highlight") if isinstance(a, dict) else getattr(a, "kind", "highlight")
                    excerpt = a.get("excerpt", "") if isinstance(a, dict) else getattr(a, "excerpt", "")
                    note = a.get("note", "") if isinstance(a, dict) else getattr(a, "note", "")
                    excerpt = excerpt or ""
                    note = note or ""
                    if kind == "highlight":
                        handle.write(f'> - 🟡 *"{excerpt}"*')
                        if note:
                            handle.write(f" — **Note:** {note}")
                        handle.write("\n")
                    elif kind == "note":
                        handle.write(f"> - 📝 **Note:** {note}")
                        if excerpt:
                            handle.write(f' *(on "{excerpt}")*')
                        handle.write("\n")
                handle.write("\n")

            if i < len(chapter_list) - 1:
                handle.write(separator)
            else:
                handle.write("\n")

    return output_path
