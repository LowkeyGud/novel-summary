"""EPUB 3 exporter (ebooklib) — Phase 1 Agent C, Phase 7 Export v2.

Structure and quality standards for EPUB 3:
* Valid EPUB 3 Navigation Document (nav.xhtml) with landmarks and TOC.
* NCX (toc.ncx) for legacy EPUB 2 e-readers.
* Full metadata: dc:title, dc:creator, dc:language, dc:identifier, dcterms:modified.
* Accessibility metadata (schema.org: accessMode, accessibilityFeature, hazard, summary).
* Series metadata (belongs-to-collection, collection-type, calibre:series).
* Per-volume grouping (nested TOC sections in nav and visible toc.xhtml).
* Cover: image cover when available (novel.cover_path), typographic cover otherwise.
* Embedded CSS (style.css, cover.css) and font typography options.
* Clean XHTML body with optional rich text formatting and reader annotations.
"""

from __future__ import annotations

import html
import uuid
from pathlib import Path
from typing import Any, Sequence

from ebooklib import epub

from contracts.entities import Novel
from exporter._common import (
    COVER_LABEL,
    format_chapter_heading,
    paragraph_css_overrides,
    read_chapter_css,
    read_cover_template,
    split_paragraphs,
)
from exporter.options import EpubFormatOptions


def _chapter_body_markup(body: str, body_html: str | None) -> str:
    """The chapter body as (X)HTML markup — rich fragment or paragraph fallback."""
    if body_html and body_html.strip():
        from rich_text import sanitize_rich_html  # local: flat import graph

        rich = sanitize_rich_html(body_html)
        if rich:
            return f'<div class="chapter-body rich-body">\n{rich}\n</div>'
    paragraphs = [
        f"<p>{html.escape(paragraph)}</p>" for paragraph in split_paragraphs(body)
    ]
    return "\n".join(paragraphs) if paragraphs else "<p></p>"


_COVER_PAGE_STYLE = """
body { margin: 0; padding: 0; }
.cover-inner {
  min-height: 90vh;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  text-align: center;
  padding: 2em 1.5em;
}
h1.cover-title {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 2.2em;
  line-height: 1.25;
  margin: 0.4em 0;
}
p.cover-author { font-size: 1.1em; color: #444; margin: 0.8em 0 0; }
p.cover-label {
  letter-spacing: 0.35em;
  text-transform: uppercase;
  font-size: 0.8em;
  color: #666;
  margin: 0 0 1.6em;
}
"""

_TOC_PAGE_STYLE = """
.toc-page h2 { font-family: Georgia, 'Times New Roman', serif; }
.toc-page ol { list-style: none; padding-left: 0; }
.toc-page li { margin: 0.45em 0; }
.toc-page a { text-decoration: none; color: #1a1a1a; }
.toc-volume-heading {
  margin-top: 1.2em;
  font-size: 1.15em;
  font-weight: bold;
  color: #222;
  border-bottom: 1px solid #ddd;
  padding-bottom: 0.2em;
}
.chapter-annotations {
  margin-top: 2em;
  padding: 1em;
  background: #f8f9fa;
  border-left: 3px solid #6366f1;
  font-size: 0.9em;
}
.chapter-annotations h3 {
  margin: 0 0 0.5em;
  font-size: 1em;
  color: #4b5563;
}
.chapter-annotations ul {
  margin: 0;
  padding-left: 1.2em;
}
"""


def _cover_fragment(novel: Novel) -> str:
    """Render templates/cover.html with escaped values (body fragment)."""
    return read_cover_template().substitute(
        title=html.escape(novel.title),
        author=html.escape(novel.author or "Unknown"),
        label=html.escape(COVER_LABEL),
    )


def _toc_fragment(chapters: Sequence[Any], heading_fn) -> str:
    """Visible table-of-contents page body with per-volume grouping."""
    blocks: list[str] = []
    current_volume = None
    in_volume_ol = False

    has_volumes = any(getattr(ch, "volume", None) for ch in chapters)

    if has_volumes:
        for chapter in chapters:
            vol = getattr(chapter, "volume", None) or "Volume 1"
            if vol != current_volume:
                if in_volume_ol:
                    blocks.append("</ol>")
                current_volume = vol
                blocks.append(f'<div class="toc-volume-heading">{html.escape(vol)}</div>')
                blocks.append("<ol>")
                in_volume_ol = True

            blocks.append(
                f'<li><a href="text/chapter-{chapter.index}.xhtml">'
                f"{html.escape(heading_fn(chapter))}</a></li>"
            )
        if in_volume_ol:
            blocks.append("</ol>")
    else:
        entries = "\n".join(
            f'<li><a href="text/chapter-{chapter.index}.xhtml">'
            f"{html.escape(heading_fn(chapter))}</a></li>"
            for chapter in chapters
        )
        blocks.append(f"<ol>\n{entries}\n</ol>")

    return f'<div class="toc-page">\n<h2>Contents</h2>\n{"".join(blocks)}\n</div>'


def _chapter_fragment(
    heading: str, body: str, body_html: str | None = None, annotations: Sequence[Any] | None = None
) -> str:
    """Body fragment for one chapter with optional reader annotations."""
    body_markup = _chapter_body_markup(body, body_html)
    annotations_html = ""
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
                f'<div class="chapter-annotations"><h3>Notes &amp; Highlights</h3>'
                f'<ul>{"".join(items)}</ul></div>'
            )

    return f"<h2>{html.escape(heading)}</h2>\n{body_markup}\n{annotations_html}"


def export_epub(
    novel: Novel,
    job_id: int,
    chapters: Sequence[Any],
    output_path: Path,
    options: EpubFormatOptions | None = None,
) -> Path:
    """Write ``chapters`` (exporter.ExportChapter list) as an EPUB 3 file."""
    opts = options or EpubFormatOptions()

    def heading(chapter) -> str:
        return format_chapter_heading(
            chapter.index,
            chapter.title,
            opts.chapter_heading_template,
            include_numbers=opts.include_chapter_numbers,
        )

    book = epub.EpubBook()
    book.set_identifier(f"urn:uuid:{uuid.uuid4()}")
    book.set_title(novel.title)
    book.set_language(novel.language or "en")
    book.add_author(novel.author or "Unknown")

    # EPUB 3 & Schema.org Accessibility Metadata
    book.add_metadata("OPF", "meta", "textual", {"property": "schema:accessMode"})
    book.add_metadata("OPF", "meta", "visual", {"property": "schema:accessMode"})
    book.add_metadata(
        "OPF", "meta", "textual", {"property": "schema:accessModeSufficient"}
    )
    book.add_metadata(
        "OPF",
        "meta",
        "structuralNavigation",
        {"property": "schema:accessibilityFeature"},
    )
    book.add_metadata(
        "OPF", "meta", "tableOfContents", {"property": "schema:accessibilityFeature"}
    )
    book.add_metadata(
        "OPF", "meta", "none", {"property": "schema:accessibilityHazard"}
    )
    book.add_metadata(
        "OPF",
        "meta",
        "This publication contains formatted chapter text and summaries.",
        {"property": "schema:accessibilitySummary"},
    )

    # Series metadata if present on novel
    series = getattr(novel, "series", None) or getattr(novel, "collection", None)
    if series:
        book.add_metadata(
            "OPF",
            "meta",
            str(series),
            {"property": "belongs-to-collection", "id": "series-collection"},
        )
        book.add_metadata(
            "OPF",
            "meta",
            "series",
            {"refines": "#series-collection", "property": "collection-type"},
        )
        book.add_metadata(
            None, "meta", "", {"name": "calibre:series", "content": str(series)}
        )

    # Shared content typography + user typography overrides
    css = epub.EpubItem(
        uid="css",
        file_name="style.css",
        media_type="text/css",
        content=(
            read_chapter_css()
            + paragraph_css_overrides(
                font_family=opts.font_family,
                font_size_pt=opts.font_size_pt,
                paragraph_style=opts.paragraph_style,
                drop_cap=opts.drop_cap,
            )
        ).encode("utf-8"),
    )
    book.add_item(css)
    cover_css = epub.EpubItem(
        uid="cover-css",
        file_name="cover.css",
        media_type="text/css",
        content=(_COVER_PAGE_STYLE + _TOC_PAGE_STYLE).encode("utf-8"),
    )
    book.add_item(cover_css)

    # Cover image embedding if available on novel.cover_path
    cover_path_str = getattr(novel, "cover_path", None)
    has_image_cover = False
    if cover_path_str:
        cp = Path(cover_path_str)
        if cp.is_file():
            try:
                book.set_cover(cp.name, cp.read_bytes())
                has_image_cover = True
            except Exception:
                has_image_cover = False

    # Typographic cover (text-based)
    cover = epub.EpubHtml(uid="cover", file_name="cover.xhtml", title="Cover")
    cover.set_content(_cover_fragment(novel))
    cover.add_link(href="style.css", rel="stylesheet", type="text/css")
    cover.add_link(href="cover.css", rel="stylesheet", type="text/css")
    book.add_item(cover)

    # Visible table-of-contents page
    toc_page = epub.EpubHtml(uid="toc-page", file_name="toc.xhtml", title="Contents")
    toc_page.set_content(_toc_fragment(chapters, heading))
    toc_page.add_link(href="style.css", rel="stylesheet", type="text/css")
    toc_page.add_link(href="cover.css", rel="stylesheet", type="text/css")
    book.add_item(toc_page)

    chapter_items: list[epub.EpubHtml] = []
    for chapter in chapters:
        display_title = heading(chapter)
        item = epub.EpubHtml(
            uid=f"chapter-{chapter.index}",
            file_name=f"text/chapter-{chapter.index}.xhtml",
            title=display_title,
        )
        item.set_content(
            _chapter_fragment(
                display_title,
                chapter.body,
                getattr(chapter, "body_html", None),
                getattr(chapter, "annotations", None),
            )
        )
        item.add_link(href="../style.css", rel="stylesheet", type="text/css")
        book.add_item(item)
        chapter_items.append(item)

    # Per-volume grouping in TOC
    has_volumes = any(getattr(ch, "volume", None) for ch in chapters)
    toc_spine: list[Any] = []
    if opts.include_cover:
        toc_spine.append(epub.Link("cover.xhtml", "Cover", "cover"))

    if has_volumes:
        current_vol = None
        vol_items: list[Any] = []
        for ch, item in zip(chapters, chapter_items):
            vol = getattr(ch, "volume", None) or "Volume 1"
            if vol != current_vol:
                if current_vol is not None and vol_items:
                    toc_spine.append((epub.Section(current_vol), list(vol_items)))
                    vol_items = []
                current_vol = vol
            vol_items.append(epub.Link(item.file_name, item.title, item.get_id()))
        if current_vol is not None and vol_items:
            toc_spine.append((epub.Section(current_vol), list(vol_items)))
    else:
        toc_spine.extend(
            epub.Link(item.file_name, item.title, item.get_id()) for item in chapter_items
        )

    book.toc = toc_spine
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())

    # Spine composition
    spine: list[object] = []
    for section in opts.sections:
        if section == "cover" and opts.include_cover:
            spine.append("cover")
        elif section == "toc" and opts.include_toc:
            spine.append(toc_page)
        elif section == "chapters":
            spine.extend(chapter_items)
    if opts.include_nav_page:
        spine.append("nav")

    book.spine = spine

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    epub.write_epub(str(output_path), book, {})
    return output_path
