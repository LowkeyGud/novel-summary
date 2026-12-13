"""Plain-text exporter — Phase 1 Agent C, format options since Phase UX.

Default layout (frozen by the Phase 1 spec, now the DEFAULT options):

    TITLE
    by AUTHOR

    Chapter 1: Title
    --------------------
    Summary text...

    Chapter 2: Title
    --------------------
    Summary text...

* header (``include_title_header``): title line, ``by {author or 'Unknown'}``,
  blank line
* each chapter: the user's ``chapter_heading_template`` (default
  ``Chapter {index}: {title}``, or just the title with
  ``include_chapter_numbers`` off), the configurable ``separator``, the
  body, and a blank line BETWEEN chapters
* UTF-8, ``newline="\n"``, one trailing newline at EOF
"""

from __future__ import annotations

from pathlib import Path

from contracts.entities import Novel

from exporter._common import format_chapter_heading
from exporter.options import TxtFormatOptions

_SEPARATOR = "-" * 20  # default separator (20 dashes)


def export_txt(
    novel: Novel,
    job_id: int,
    chapters,
    output_path: Path,
    options: TxtFormatOptions | None = None,
) -> Path:
    """Write ``chapters`` (exporter.ExportChapter list) as a UTF-8 text file."""
    opts = options or TxtFormatOptions()
    separator = opts.separator if opts.separator.strip() else _SEPARATOR

    lines: list[str] = []
    if opts.include_title_header:
        lines += [novel.title, f"by {novel.author or 'Unknown'}", ""]
    for position, chapter in enumerate(chapters):
        if position > 0:
            lines.append("")  # blank line between chapters
        heading = format_chapter_heading(
            chapter.index,
            chapter.title,
            opts.chapter_heading_template,
            include_numbers=opts.include_chapter_numbers,
        )
        lines.append(heading)
        lines.append(separator)
        lines.append(chapter.body.rstrip("\n"))
    content = "\n".join(lines) + "\n"  # trailing newline at EOF

    with open(output_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
    return output_path
