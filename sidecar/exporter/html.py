"""Single-file HTML exporter — Phase 7 Export v2.

Generates a self-contained, responsive HTML5 document with:
* Clean typography and embedded CSS styles
* Automatic dark mode / light mode theme support
* Interactive Table of Contents with jump links and volume grouping
* Formatted chapter headings and rich HTML / paragraph bodies
* Support for BOTH mode (summary + original sections per chapter)
* Reader highlights and notes rendering
* Print-friendly page-break styling
* Streaming directly to disk via buffered writer (O(1) memory per chapter)
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Iterable, Sequence

from contracts.entities import Novel
from exporter._common import (
    COVER_LABEL,
    format_chapter_heading,
    paragraph_css_overrides,
    read_chapter_css,
    split_paragraphs,
)
from exporter.epub import _chapter_body_markup
from exporter.options import HtmlFormatOptions

_HTML_EMBEDDED_CSS = """
:root {
  --bg-color: #ffffff;
  --text-color: #1a1a1a;
  --muted-color: #666666;
  --border-color: #e5e7eb;
  --accent-color: #4f46e5;
  --note-bg: #f8fafc;
  --note-border: #6366f1;
}

@media (prefers-color-scheme: dark) {
  :root {
    --bg-color: #121212;
    --text-color: #e0e0e0;
    --muted-color: #9e9e9e;
    --border-color: #2d3748;
    --accent-color: #818cf8;
    --note-bg: #1e1e2e;
    --note-border: #818cf8;
  }
}

body {
  background-color: var(--bg-color);
  color: var(--text-color);
  max-width: 48em;
  margin: 0 auto;
  padding: 2.5em 1.5em;
  line-height: 1.6;
}

.book-header {
  text-align: center;
  padding-bottom: 2.5em;
  border-bottom: 2px solid var(--border-color);
  margin-bottom: 3em;
}

.book-header h1 {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 2.6em;
  margin: 0 0 0.3em;
  line-height: 1.2;
}

.book-header .author {
  font-size: 1.2em;
  color: var(--muted-color);
  margin: 0.5em 0;
}

.book-header .badge {
  display: inline-block;
  font-size: 0.8em;
  text-transform: uppercase;
  letter-spacing: 0.2em;
  color: var(--muted-color);
  margin-top: 1em;
}

.toc-card {
  background: var(--note-bg);
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 1.5em 2em;
  margin-bottom: 3.5em;
}

.toc-card h2 {
  font-family: Georgia, 'Times New Roman', serif;
  margin-top: 0;
  border-bottom: 1px solid var(--border-color);
  padding-bottom: 0.5em;
}

.toc-card ol {
  list-style: none;
  padding-left: 0;
  margin: 0;
}

.toc-card li {
  margin: 0.5em 0;
}

.toc-card a {
  color: var(--accent-color);
  text-decoration: none;
}

.toc-card a:hover {
  text-decoration: underline;
}

.toc-volume-header {
  margin-top: 1.2em;
  font-weight: bold;
  font-size: 1.1em;
  color: var(--text-color);
}

section.chapter {
  margin-bottom: 4em;
  padding-bottom: 2.5em;
  border-bottom: 1px solid var(--border-color);
}

section.chapter:last-of-type {
  border-bottom: none;
}

section.chapter h2 {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 1.8em;
  margin-bottom: 1em;
  color: var(--text-color);
}

.chapter-mode-section {
  margin-top: 1.5em;
}

.chapter-mode-section h3 {
  font-size: 1.2em;
  color: var(--accent-color);
  border-bottom: 1px dashed var(--border-color);
  padding-bottom: 0.2em;
}

.chapter-annotations {
  margin-top: 2em;
  padding: 1.2em;
  background-color: var(--note-bg);
  border-left: 4px solid var(--note-border);
  border-radius: 0 6px 6px 0;
}

.chapter-annotations h4 {
  margin: 0 0 0.6em;
  font-size: 0.95em;
  color: var(--muted-color);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.chapter-annotations ul {
  margin: 0;
  padding-left: 1.2em;
}

.chapter-annotations li {
  margin: 0.35em 0;
}

@media print {
  body {
    max-width: 100%;
    padding: 0;
    color: #000;
    background: #fff;
  }
  .book-header {
    page-break-after: always;
  }
  .toc-card {
    page-break-after: always;
    border: none;
    background: transparent;
    padding: 0;
  }
  section.chapter.break-page {
    page-break-before: always;
  }
}
"""


def export_html(
    novel: Novel,
    job_id: int,
    chapters: Sequence[Any] | Iterable[Any],
    output_path: Path,
    options: HtmlFormatOptions | None = None,
    one_chapter_per_page: bool = True,
) -> Path:
    """Write ``chapters`` as a single-file, self-contained HTML5 document."""
    opts = options or HtmlFormatOptions()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    chapter_list = list(chapters) if isinstance(chapters, (list, tuple)) else list(chapters)

    def heading(chapter: Any) -> str:
        return format_chapter_heading(
            chapter.index,
            chapter.title,
            opts.chapter_heading_template,
            include_numbers=opts.include_chapter_numbers,
        )

    with open(output_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("<!DOCTYPE html>\n")
        handle.write(f'<html lang="{html.escape(novel.language or "en")}">\n')
        handle.write("<head>\n<meta charset=\"utf-8\"/>\n")
        handle.write(f"<title>{html.escape(novel.title)}</title>\n")
        handle.write('<meta name="viewport" content="width=device-width, initial-scale=1.0"/>\n')
        handle.write("<style>\n")
        handle.write(read_chapter_css())
        handle.write("\n")
        handle.write(
            paragraph_css_overrides(
                font_family=opts.font_family,
                font_size_pt=opts.font_size_pt,
                paragraph_style=opts.paragraph_style,
                drop_cap=opts.drop_cap,
            )
        )
        handle.write("\n")
        handle.write(_HTML_EMBEDDED_CSS)
        handle.write("\n</style>\n</head>\n<body>\n")

        # Header / Cover
        if opts.include_cover:
            handle.write('<header class="book-header">\n')
            handle.write(f"<h1>{html.escape(novel.title)}</h1>\n")
            handle.write(f'<p class="author">by {html.escape(novel.author or "Unknown")}</p>\n')
            handle.write(f'<span class="badge">{html.escape(COVER_LABEL)}</span>\n')
            handle.write("</header>\n\n")

        # Table of contents
        if opts.include_toc and chapter_list:
            handle.write('<nav class="toc-card">\n<h2>Contents</h2>\n')
            current_vol = None
            in_vol_ol = False

            has_volumes = any(getattr(ch, "volume", None) for ch in chapter_list)
            if has_volumes:
                for chapter in chapter_list:
                    vol = getattr(chapter, "volume", None) or "Volume 1"
                    if vol != current_vol:
                        if in_vol_ol:
                            handle.write("</ol>\n")
                        current_vol = vol
                        handle.write(f'<div class="toc-volume-header">{html.escape(vol)}</div>\n')
                        handle.write("<ol>\n")
                        in_vol_ol = True
                    disp_heading = heading(chapter)
                    handle.write(
                        f'<li><a href="#chapter-{chapter.index}">{html.escape(disp_heading)}</a></li>\n'
                    )
                if in_vol_ol:
                    handle.write("</ol>\n")
            else:
                handle.write("<ol>\n")
                for chapter in chapter_list:
                    disp_heading = heading(chapter)
                    handle.write(
                        f'<li><a href="#chapter-{chapter.index}">{html.escape(disp_heading)}</a></li>\n'
                    )
                handle.write("</ol>\n")
            handle.write("</nav>\n\n")

        # Chapters main section
        handle.write('<main class="chapters">\n')
        break_class = " break-page" if one_chapter_per_page else ""

        for chapter in chapter_list:
            disp_heading = heading(chapter)
            handle.write(f'<section class="chapter{break_class}" id="chapter-{chapter.index}">\n')
            handle.write(f"<h2>{html.escape(disp_heading)}</h2>\n")

            summary_text = getattr(chapter, "summary", None)
            original_text = getattr(chapter, "original", None)
            if summary_text and original_text:
                handle.write('<div class="chapter-mode-section">\n<h3>Summary</h3>\n')
                handle.write(_chapter_body_markup(summary_text, getattr(chapter, "body_html", None)))
                handle.write('\n</div>\n<div class="chapter-mode-section">\n<h3>Original Text</h3>\n')
                handle.write(_chapter_body_markup(original_text, None))
                handle.write("\n</div>\n")
            else:
                body_block = _chapter_body_markup(
                    chapter.body, getattr(chapter, "body_html", None)
                )
                handle.write(f"{body_block}\n")

            annotations = getattr(chapter, "annotations", None)
            if annotations:
                items = []
                for a in annotations:
                    kind = a.get("kind", "highlight") if isinstance(a, dict) else getattr(a, "kind", "highlight")
                    raw_excerpt = a.get("excerpt", "") if isinstance(a, dict) else getattr(a, "excerpt", "")
                    raw_note = a.get("note", "") if isinstance(a, dict) else getattr(a, "note", "")
                    excerpt = html.escape(raw_excerpt or "")
                    note = html.escape(raw_note or "")
                    if kind == "highlight":
                        items.append(
                            f'<li><strong>Highlight:</strong> "{excerpt}"'
                            + (f"<br/><em>Note:</em> {note}" if note else "")
                            + "</li>"
                        )
                    elif kind == "note":
                        items.append(
                            f"<li><strong>Note:</strong> {note}"
                            + (f'<br/><em>Anchor:</em> "{excerpt}"' if excerpt else "")
                            + "</li>"
                        )
                if items:
                    handle.write(
                        f'<div class="chapter-annotations"><h4>Notes &amp; Highlights</h4>'
                        f'<ul>{"".join(items)}</ul></div>\n'
                    )

            handle.write("</section>\n\n")

        handle.write("</main>\n</body>\n</html>\n")

    return output_path
