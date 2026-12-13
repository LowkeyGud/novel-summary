"""PDF exporter (Playwright via system Edge/Chrome) — Phase 7 Export v2.

Renders print-optimized HTML/CSS through system Edge/Chrome via Playwright
`page.pdf()`. Eliminates the GTK3 / WeasyPrint dependency entirely so PDF
exports work out of the box on a clean Windows 10 install.

The document is composed from :class:`PdfFormatOptions`: the ordered
``sections`` list places cover / TOC / chapters, the paged-media rules
(page size, margins, page numbers, running headers) follow the toggles, and
typography (fonts, paragraph style, heading template, drop cap) mirrors
the EPUB behavior.

Running headers use the book title on @top-center, and a counter(page)
footer on @bottom-center, both suppressed on the cover page via @page :first.
TOC entries link to #chapter-N and reflect real target page numbers via a
lightweight two-pass layout pass.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import html
import io
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Sequence

from contracts.entities import Novel
from exporter._common import (
    COVER_LABEL,
    format_chapter_heading,
    paragraph_css_overrides,
    read_chapter_css,
    read_cover_template,
    split_paragraphs,
)
from exporter.epub import _chapter_body_markup
from exporter.options import PdfFormatOptions


def _page_rules(opts: PdfFormatOptions, book_title: str) -> str:
    """@page semantics from user options (size, margins, running header/footer)."""
    # Escape quotes for CSS content string
    escaped_title = book_title.replace("\\", "\\\\").replace('"', '\\"')
    top = (
        f'  @top-center {{\n    content: "{escaped_title}";\n    font-size: 9pt;\n    color: #666;\n  }}\n'
        if opts.include_running_header
        else ""
    )
    bottom = (
        "  @bottom-center {\n    content: counter(page);\n    font-size: 9pt;\n  }\n"
        if opts.include_page_numbers
        else ""
    )
    return (
        "@page {\n"
        f"  size: {opts.page_size};\n"
        f"  margin: {opts.page_margins_cm}cm {opts.page_margins_cm}cm "
        f"{opts.page_margins_cm + 0.5}cm {opts.page_margins_cm}cm;\n"
        f"{top}{bottom}}}\n"
        "@page :first {\n"
        "  @top-center { content: none; }\n"
        "  @bottom-center { content: none; }\n"
        "}\n"
    )


_PDF_LAYOUT_CSS = """
body { margin: 0; padding: 0; }

/* --- typographic cover (page 1) --- */
.cover {
  page-break-after: always;
  break-after: page;
}
h1.cover-title {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 28pt;
  line-height: 1.3;
  text-align: center;
  margin: 6cm 1cm 0;
}
p.cover-author { text-align: center; font-size: 13pt; color: #444; margin-top: 0.8cm; }
p.cover-label {
  text-align: center;
  letter-spacing: 0.35em;
  text-transform: uppercase;
  font-size: 10pt;
  color: #666;
  margin-top: 1.2cm;
}

/* --- table of contents page --- */
.toc {
  page-break-after: always;
  break-after: page;
}
.toc h2 { font-size: 18pt; font-family: Georgia, 'Times New Roman', serif; }
.toc ol { list-style: none; padding-left: 0; }
.toc li {
  margin: 0.45em 0;
  display: flex;
  justify-content: space-between;
  align-items: baseline;
}
.toc a { text-decoration: none; color: #1a1a1a; }
.toc a:hover { text-decoration: underline; }
.toc-page-num {
  color: #666;
  font-size: 0.95em;
  margin-left: 1em;
}
.toc-volume-header {
  margin-top: 1.2em;
  margin-bottom: 0.4em;
  font-size: 1.1em;
  font-weight: bold;
  color: #333;
  border-bottom: 1px solid #ccc;
  padding-bottom: 0.2em;
}

/* --- chapters --- */
section.chapter {
  page-break-before: always;
  break-before: page;
}
.chapter-annotations {
  margin-top: 2em;
  padding: 1em;
  background: #f8f9fa;
  border-left: 3px solid #6366f1;
  font-size: 0.9em;
}
.chapter-annotations h4 {
  margin: 0 0 0.5em;
  font-size: 1em;
  color: #4b5563;
}
.chapter-annotations ul {
  margin: 0;
  padding-left: 1.2em;
}
"""


def _cover_section(novel: Novel) -> str:
    """Cover page markup — typographic layout (no external images required)."""
    fragment = read_cover_template().substitute(
        title=html.escape(novel.title),
        author=html.escape(novel.author or "Unknown"),
        label=html.escape(COVER_LABEL),
    )
    return f'<section class="cover">\n{fragment}\n</section>'


def _toc_section(chapters: Sequence[Any], heading_fn) -> str:
    """TOC page markup with per-volume grouping and target page number placeholders."""
    items: list[str] = []
    current_volume = None

    for chapter in chapters:
        vol = getattr(chapter, "volume", None)
        if vol and vol != current_volume:
            current_volume = vol
            items.append(f'<li class="toc-volume-header">{html.escape(vol)}</li>')

        display_heading = html.escape(heading_fn(chapter))
        items.append(
            f'<li><a href="#chapter-{chapter.index}">{display_heading}</a>'
            f'<span class="toc-page-num" id="toc-num-{chapter.index}"></span></li>'
        )

    entries = "\n".join(items)
    return (
        '<section class="toc">\n'
        "<h2>Contents</h2>\n"
        f"<ol>\n{entries}\n</ol>\n"
        "</section>"
    )


def _chapter_section(chapter: Any, heading: str, one_chapter_per_page: bool = True) -> str:
    """Chapter section markup with rich body support and optional reader annotations."""
    body_block = _chapter_body_markup(
        chapter.body, getattr(chapter, "body_html", None)
    )

    annotations_html = ""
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
            annotations_html = (
                f'<div class="chapter-annotations"><h4>Notes &amp; Highlights</h4>'
                f'<ul>{"".join(items)}</ul></div>'
            )

    break_style = "" if one_chapter_per_page else ' style="page-break-before: auto; break-before: auto; margin-top: 2.5em;"'
    return (
        f'<section class="chapter" id="chapter-{chapter.index}"{break_style}>\n'
        f"<h2>{html.escape(heading)}</h2>\n"
        f"{body_block}\n"
        f"{annotations_html}\n"
        "</section>"
    )


def _launch_browser(playwright):
    """Launch headless browser using system Edge or Chrome."""
    for channel in ("msedge", "chrome", None):
        try:
            return playwright.chromium.launch(channel=channel, headless=True)
        except Exception:
            continue
    raise RuntimeError(
        "Could not launch browser for PDF export. Please ensure Microsoft Edge "
        "or Google Chrome is installed on this system."
    )


def _render_pdf_sync(
    html_doc: str,
    output_path: Path,
    opts: PdfFormatOptions,
    chapters: Sequence[Any],
    heading_fn,
) -> Path:
    from playwright.sync_api import sync_playwright

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".html", encoding="utf-8", delete=False
    ) as tmp_file:
        tmp_file.write(html_doc)
        temp_html_path = Path(tmp_file.name)

    try:
        with sync_playwright() as pw:
            browser = _launch_browser(pw)
            try:
                page = browser.new_page()
                page.goto(temp_html_path.as_uri(), wait_until="networkidle")

                # Pass 1: If TOC is included, generate initial PDF to resolve real page numbers
                if opts.include_toc:
                    initial_pdf_bytes = page.pdf(
                        format=opts.page_size,
                        prefer_css_page_size=True,
                        print_background=True,
                    )
                    import pypdf
                    reader = pypdf.PdfReader(io.BytesIO(initial_pdf_bytes))
                    chapter_pages: dict[int, int] = {}
                    for page_idx, p_obj in enumerate(reader.pages):
                        page_num = page_idx + 1
                        text = p_obj.extract_text() or ""
                        # Skip TOC page itself
                        if "Contents" in text and page_num <= 3:
                            continue
                        for ch in chapters:
                            if ch.index not in chapter_pages:
                                h = heading_fn(ch)
                                if h in text or f"Chapter {ch.index}" in text:
                                    chapter_pages[ch.index] = page_num

                    if chapter_pages:
                        page.evaluate(
                            """(pages) => {
                                for (const [idx, num] of Object.entries(pages)) {
                                    const el = document.getElementById('toc-num-' + idx);
                                    if (el) el.textContent = String(num);
                                }
                            }""",
                            chapter_pages,
                        )

                # Final pass: render directly to output_path
                page.pdf(
                    path=str(output_path),
                    format=opts.page_size,
                    prefer_css_page_size=True,
                    print_background=True,
                )
            finally:
                browser.close()
    finally:
        try:
            temp_html_path.unlink(missing_ok=True)
        except Exception:
            pass

    return output_path


def export_pdf(
    novel: Novel,
    job_id: int,
    chapters: Sequence[Any],
    output_path: Path,
    options: PdfFormatOptions | None = None,
    one_chapter_per_page: bool = True,
) -> Path:
    """Write ``chapters`` (exporter.ExportChapter list) as a PDF file using system Edge/Chrome."""
    opts = options or PdfFormatOptions()

    def heading(chapter) -> str:
        return format_chapter_heading(
            chapter.index,
            chapter.title,
            opts.chapter_heading_template,
            include_numbers=opts.include_chapter_numbers,
        )

    chapter_block = "\n".join(
        _chapter_section(chapter, heading(chapter), one_chapter_per_page=one_chapter_per_page)
        for chapter in chapters
    )
    section_blocks = {
        "cover": _cover_section(novel) if opts.include_cover else None,
        "toc": _toc_section(chapters, heading) if opts.include_toc else None,
        "chapters": chapter_block,
    }
    body = "\n".join(
        block for block in (section_blocks[section] for section in opts.sections)
        if block
    )
    html_doc = (
        "<!DOCTYPE html>\n"
        '<html lang="{}">\n'
        '<head>\n<meta charset="utf-8"/>\n'
        "<title>{}</title>\n"
        "<style>{}{}{}{}</style>\n"
        "</head>\n"
        "<body>\n{}\n</body>\n"
        "</html>\n"
    ).format(
        html.escape(novel.language or "en"),
        html.escape(novel.title),
        _page_rules(opts, novel.title),
        read_chapter_css(),
        paragraph_css_overrides(
            font_family=opts.font_family,
            font_size_pt=opts.font_size_pt,
            paragraph_style=opts.paragraph_style,
            drop_cap=opts.drop_cap,
        ),
        _PDF_LAYOUT_CSS,
        body,
    )

    # Safe execution across sync and async contexts (Playwright sync requires no running loop)
    try:
        asyncio.get_running_loop()
        in_loop = True
    except RuntimeError:
        in_loop = False

    if in_loop:
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(
                _render_pdf_sync, html_doc, output_path, opts, chapters, heading
            ).result()
    else:
        return _render_pdf_sync(html_doc, output_path, opts, chapters, heading)
