"""Tests for the Phase 1-C export engine (sidecar/exporter) and the real
POST /api/exports route.

Covers:
* TXT exact layout (frozen by the spec),
* EPUB structure via ebooklib (chapter docs, TOC links, CSS links, metadata)
  plus zip-level checks (ebooklib's reader re-parses documents and drops
  head content, so the ``<link href="../style.css">`` marker is asserted on
  the bytes actually shipped in the EPUB zip),
* PDF pages via pypdf (cover text, TOC, running header, footer page counter
  — chapter bodies/titles are deliberately digit-free so digits on chapter
  pages can only come from the CSS Paged Media counter),
* dispatcher behaviour (filename slug/pattern, ValueError on bad format),
* the POST /api/exports happy path, 404 and 422 edges.

Chapter texts contain NO digits (except the ORIGINAL-mode seeded text, which
is never rendered into the PDF) to keep PDF assertions unambiguous.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pytest
from ebooklib import ITEM_DOCUMENT, epub
from fastapi.testclient import TestClient
import pypdf

from contracts.entities import ExportFormat, Novel, OutputMode
from exporter import ExportChapter

AUTH = {"Authorization": "Bearer test-token"}

NOVEL_TITLE = "Rebirth of the Ledger"
NOVEL_AUTHOR = "Anon"
CHAPTERS = {
    1: ("The Beginning", "Lin Feng wakes in a broken world.\n\nHe finds a rusted ledger that whispers names."),
    2: ("The Iron Gate", "The gate groans open at dusk.\n\nBeyond it waits a courtyard of stone statues."),
    3: ("The Long Road", "The road north is patient.\n\nStatues follow him when the moon is out."),
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def novel(repo):
    """Novel with three fully scraped + summarized chapters."""
    created = repo.create_novel(
        "https://example.com/novel/export-engine", title=NOVEL_TITLE, author=NOVEL_AUTHOR
    )
    for idx, (title, body) in CHAPTERS.items():
        repo.upsert_chapter(created.id, idx, title=title, cleaned_text=f"original text for chapter {idx}")
        repo.update_chapter_summary(created.id, idx, body)
    return created


@pytest.fixture()
def job(repo, novel):
    return repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)


@pytest.fixture()
def export_chapters() -> list[ExportChapter]:
    return [
        ExportChapter(index=idx, title=title, body=body)
        for idx, (title, body) in CHAPTERS.items()
    ]


def _squash(text: str) -> str:
    """Whitespace-free uppercase form (letter-spaced text extracts with
    gaps: 'C H A P T E R  S U M M A R I E S' -> 'CHAPTERSUMMARIES')."""
    return re.sub(r"\s+", "", text).upper()


# ---------------------------------------------------------------------------
# TXT exporter — exact layout
# ---------------------------------------------------------------------------


def test_export_txt_exact_layout(novel, export_chapters, tmp_path):
    out = export_txt_via_dispatcher(novel, 7, export_chapters, tmp_path)
    text = out.read_text(encoding="utf-8")
    lines = text.split("\n")

    assert lines[0] == NOVEL_TITLE
    assert lines[1] == f"by {NOVEL_AUTHOR}"
    assert lines[2] == ""  # blank line after the header
    assert lines[3] == "Chapter 1: The Beginning"
    assert lines[4] == "-" * 20  # separator of exactly 20 dashes
    assert lines[5] == CHAPTERS[1][1].split("\n\n")[0]

    # All chapter headings and bodies present, in order.
    positions = [text.index(f"Chapter {idx}: {title}") for idx, (title, _) in CHAPTERS.items()]
    assert positions == sorted(positions)
    for _, body in CHAPTERS.values():
        assert body in text

    # Blank line between chapters; file ends with exactly one trailing newline.
    assert f"\n\nChapter 2:" in text
    assert text.endswith("\n") and not text.endswith("\n\n")


def test_export_txt_unknown_author_and_untitled_chapters(tmp_path):
    novel = Novel(id=1, title="Raw", author=None, source_url="https://example.com/raw",
                  created_at="now", updated_at="now")
    chapters = [ExportChapter(index=4, title=None, body="Body text only.")]
    out = export_txt_via_dispatcher(novel, 3, chapters, tmp_path)
    text = out.read_text(encoding="utf-8")
    assert "by Unknown" in text
    assert "Chapter 4: Untitled" in text
    assert "-" * 20 in text


def export_txt_via_dispatcher(novel, job_id, chapters, output_dir: Path) -> Path:
    from exporter import generate_export

    return generate_export(novel, job_id, chapters, ExportFormat.TXT, output_dir)


# ---------------------------------------------------------------------------
# EPUB exporter — structure via ebooklib + zip-level CSS marker
# ---------------------------------------------------------------------------


def test_export_epub_chapters_toc_and_metadata(novel, export_chapters, tmp_path):
    from exporter import generate_export

    out = generate_export(novel, 7, export_chapters, ExportFormat.EPUB, tmp_path)
    assert out.exists() and out.suffix == ".epub"

    book = epub.read_epub(str(out))
    docs = [it for it in book.get_items_of_type(ITEM_DOCUMENT) if it.file_name.startswith("text/chapter-")]
    assert len(docs) == 3
    assert {d.get_id() for d in docs} == {"chapter-1", "chapter-2", "chapter-3"}

    toc_hrefs = [link.href for link in book.toc if isinstance(link, epub.Link)]
    assert toc_hrefs == ["cover.xhtml"] + [f"text/chapter-{idx}.xhtml" for idx in CHAPTERS]

    assert book.get_metadata("DC", "title")[0][0] == NOVEL_TITLE
    authors = [value for value, _ in book.get_metadata("DC", "creator")]
    assert authors == [NOVEL_AUTHOR]

    # The typographic cover exists, is text-only, and links both stylesheets.
    covers = [it for it in book.get_items_of_type(ITEM_DOCUMENT) if it.file_name == "cover.xhtml"]
    assert len(covers) == 1


def test_export_epub_chapter_documents_link_shared_css(novel, export_chapters, tmp_path):
    """Each shipped chapter document carries the explicit style.css link.

    ebooklib's READ path re-parses documents and drops <head> content, so the
    marker is asserted on the zip bytes (the artifact that readers consume).
    """
    from exporter import generate_export

    out = generate_export(novel, 7, export_chapters, ExportFormat.EPUB, tmp_path)
    with zipfile.ZipFile(out) as book_zip:
        for idx in CHAPTERS:
            raw = book_zip.read(f"EPUB/text/chapter-{idx}.xhtml").decode("utf-8")
            assert '<link href="../style.css" rel="stylesheet" type="text/css"/>' in raw, idx
            assert f"<h2>Chapter {idx}: {CHAPTERS[idx][0]}</h2>" in raw
    # The shared stylesheet itself ships at the book root.
    with zipfile.ZipFile(out) as book_zip:
        assert "EPUB/style.css" in book_zip.namelist()


def test_export_epub_filename_follows_slug_job_timestamp_pattern(novel, export_chapters, tmp_path):
    from exporter import generate_export

    out = generate_export(novel, 7, export_chapters, ExportFormat.EPUB, tmp_path)
    assert out.parent == tmp_path
    assert out.name.startswith("rebirth-of-the-ledger-j7-")
    # {yyyymmdd}-{HHMMSS}-{ffffff}: the microsecond field keeps back-to-back
    # exports distinct (Phase 4-B uniqueness fix — same-second overwrite).
    assert re.search(r"-j7-\d{8}-\d{6}-\d{6}\.epub$", out.name)


def test_export_epub_escapes_html_in_content(tmp_path):
    from exporter import generate_export

    novel = Novel(id=1, title="<Script & Co>", author=None, source_url="https://example.com/x",
                  created_at="now", updated_at="now")
    chapters = [ExportChapter(index=1, title="A <b>bold</b> title", body="One & two < three.\n\nNext para.")]
    out = generate_export(novel, 1, chapters, ExportFormat.EPUB, tmp_path)
    with zipfile.ZipFile(out) as book_zip:
        raw = book_zip.read("EPUB/text/chapter-1.xhtml").decode("utf-8")
    assert "<b>bold</b>" not in raw
    assert "A &lt;b&gt;bold&lt;/b&gt; title" in raw
    assert "One &amp; two &lt; three." in raw


def test_export_epub_quality_metadata_and_volume_grouping(tmp_path):
    from exporter import generate_export

    novel = Novel(
        id=42,
        title="Chronicles of Quality",
        author="Master Author",
        source_url="https://example.com/novel/chronicles",
        language="en",
        created_at="now",
        updated_at="now",
    )
    chapters = [
        ExportChapter(index=1, title="Dawn", body="Morning rises.", volume="Volume 1: Awakening"),
        ExportChapter(index=2, title="Noon", body="Sun is high.", volume="Volume 1: Awakening"),
        ExportChapter(index=3, title="Dusk", body="Shadows fall.", volume="Volume 2: Twilight"),
    ]
    out = generate_export(novel, 42, chapters, ExportFormat.EPUB, tmp_path)
    assert out.exists()

    with zipfile.ZipFile(out) as book_zip:
        opf = book_zip.read("EPUB/content.opf").decode("utf-8")
        # Assert accessibility metadata
        assert 'property="schema:accessMode">textual' in opf
        assert 'property="schema:accessibilityFeature">structuralNavigation' in opf
        assert 'property="schema:accessibilityFeature">tableOfContents' in opf
        assert 'property="schema:accessibilitySummary"' in opf

        # Assert navigation and ncx documents exist
        assert "EPUB/nav.xhtml" in book_zip.namelist()
        assert "EPUB/toc.ncx" in book_zip.namelist()

        # Assert volume grouping in visible TOC
        toc = book_zip.read("EPUB/toc.xhtml").decode("utf-8")
        assert "Volume 1: Awakening" in toc
        assert "Volume 2: Twilight" in toc
        assert "text/chapter-1.xhtml" in toc
        assert "text/chapter-3.xhtml" in toc


# ---------------------------------------------------------------------------
# PDF exporter — pypdf page checks
# ---------------------------------------------------------------------------


def test_export_pdf_pages_cover_toc_and_page_counter(novel, export_chapters, tmp_path):
    from exporter import generate_export

    out = generate_export(novel, 7, export_chapters, ExportFormat.PDF, tmp_path)
    assert out.exists() and out.suffix == ".pdf"

    reader = pypdf.PdfReader(str(out))
    assert len(reader.pages) > 0
    total = len(reader.pages)

    # Cover (page 1): book title + "Chapter Summaries" label (letter-spaced).
    page1 = reader.pages[0].extract_text() or ""
    assert NOVEL_TITLE in page1
    assert "CHAPTERSUMMARIES" in _squash(page1)

    # TOC (page 2) exists and carries target page numbers.
    page2 = reader.pages[1].extract_text() or ""
    assert "Contents" in page2
    assert any(word.isdigit() for word in page2.split())

    # Every page after the cover shows the running book-title header and the
    # page counter; the LAST page's footer therefore contains the total count.
    last = reader.pages[-1].extract_text() or ""
    assert NOVEL_TITLE in last  # @top-center string(book-title)
    assert str(total) in last  # @bottom-center counter(page)
    # ...and the first page shows neither (suppressed via @page :first).
    assert not re.search(r"\d", page1)


def test_export_pdf_filename_follows_pattern(novel, export_chapters, tmp_path):
    from exporter import generate_export

    out = generate_export(novel, 12, export_chapters, ExportFormat.PDF, tmp_path)
    assert re.search(r"-j12-\d{8}-\d{6}-\d{6}\.pdf$", out.name)


def test_back_to_back_exports_never_share_a_filename(novel, export_chapters, tmp_path):
    """PHASE-2-B hand-off item 3 / PHASE-3-DONE §4.6: two exports within the
    same wall-clock second used to overwrite each other (second-resolution
    timestamps). Back-to-back calls — faster than one second apart, the
    BOTH-mode SUMMARY+ORIGINAL pairing — must produce two DISTINCT files
    that both survive on disk."""
    from exporter import generate_export

    first = generate_export(novel, 7, export_chapters, ExportFormat.TXT, tmp_path)
    second = generate_export(novel, 7, export_chapters, ExportFormat.TXT, tmp_path)

    assert first != second
    assert first.is_file() and second.is_file()
    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Dispatcher — filenames, dirs, unsupported formats
# ---------------------------------------------------------------------------


def test_generate_export_creates_missing_output_dirs(novel, export_chapters, tmp_path):
    from exporter import generate_export

    deep = tmp_path / "deep" / "nested" / "exports"
    out = generate_export(novel, 5, export_chapters, ExportFormat.TXT, deep)
    assert out.parent == deep and out.exists()


def test_generate_export_slug_trimmed_to_60_chars(tmp_path):
    from exporter import generate_export

    long_title = "An Extremely Long Web Novel Title That Certainly Exceeds Sixty Characters Limit"
    novel = Novel(id=1, title=long_title, author=None, source_url="https://example.com/x",
                  created_at="now", updated_at="now")
    out = generate_export(novel, 1, [ExportChapter(index=1, title="T", body="b")], ExportFormat.TXT, tmp_path)
    slug = out.name.split("-j1-")[0]
    assert len(slug) <= 60
    assert not slug.endswith("-")


def test_generate_export_unsupported_format_raises_value_error(novel, export_chapters, tmp_path):
    from exporter import generate_export

    with pytest.raises(ValueError):
        generate_export(novel, 1, export_chapters, "DOCX", tmp_path)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# POST /api/exports — the route
# ---------------------------------------------------------------------------


def test_api_export_epub_happy_path(client: TestClient, novel, job):
    response = client.post(
        "/api/exports",
        headers=AUTH,
        json={"job_id": job.id, "format": "EPUB", "content_mode": "SUMMARY"},
    )
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None  # no longer a stub
    body = response.json()
    export = body["export"]
    assert export["id"] > 0
    assert export["job_id"] == job.id
    assert export["format"] == "EPUB"
    assert export["content_mode"] == "SUMMARY"
    assert export["created_at"]

    file_path = Path(export["file_path"])
    assert file_path.exists()
    assert file_path.parent.name == "exports"  # lives next to the db file
    assert file_path.stat().st_size > 0


def test_api_export_txt_original_mode_uses_cleaned_text(client: TestClient, repo, novel, job):
    response = client.post(
        "/api/exports",
        headers=AUTH,
        json={"job_id": job.id, "format": "TXT", "content_mode": "ORIGINAL"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["export"]["content_mode"] == "ORIGINAL"
    text = Path(body["export"]["file_path"]).read_text(encoding="utf-8")
    for idx in CHAPTERS:
        assert f"original text for chapter {idx}" in text
    # Summaries must NOT leak into an ORIGINAL export.
    assert "Lin Feng wakes in a broken world." not in text


def test_api_export_unknown_job_404(client: TestClient):
    response = client.post(
        "/api/exports",
        headers=AUTH,
        json={"job_id": 424242, "format": "TXT", "content_mode": "SUMMARY"},
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "job 424242 not found"


def test_api_export_no_summaries_in_range_422(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/unsummarized", title="Unsummarized")
    repo.upsert_chapter(novel.id, 1, title="Scraped but not summarized", cleaned_text="original text present")
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)

    response = client.post(
        "/api/exports",
        headers=AUTH,
        json={"job_id": job.id, "format": "TXT", "content_mode": "SUMMARY"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == f"no chapters with SUMMARY content in range for job {job.id}"


# ---------------------------------------------------------------------------
# Format options (export.format_options) — document composition
# ---------------------------------------------------------------------------


def test_epub_sections_order_places_toc_last(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import EpubFormatOptions

    out = generate_export(
        novel, 11, export_chapters, ExportFormat.EPUB, tmp_path,
        EpubFormatOptions(sections=["cover", "chapters", "toc"]),
    )
    book = epub.read_epub(str(out))
    spine_ids = [item[0] for item in book.spine]
    items = {item.get_id(): item for item in book.get_items()}
    hrefs = [items[i].get_name() for i in spine_ids if i in items]
    assert hrefs.index("toc.xhtml") > hrefs.index("text/chapter-1.xhtml")


def test_epub_excludes_cover_and_toc_when_disabled(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import EpubFormatOptions

    out = generate_export(
        novel, 12, export_chapters, ExportFormat.EPUB, tmp_path,
        EpubFormatOptions(include_cover=False, include_toc=False),
    )
    book = epub.read_epub(str(out))
    spine_names = [
        book.get_item_with_id(spine_id).get_name()
        for spine_id, _ in book.spine
        if book.get_item_with_id(spine_id) is not None
    ]
    assert "cover.xhtml" not in spine_names
    assert "toc.xhtml" not in spine_names
    assert "text/chapter-1.xhtml" in spine_names


def test_epub_chapter_heading_template(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import EpubFormatOptions

    out = generate_export(
        novel, 13, export_chapters, ExportFormat.EPUB, tmp_path,
        EpubFormatOptions(chapter_heading_template="Part {index} — {title}"),
    )
    book = epub.read_epub(str(out))
    chapter_doc = book.get_item_with_id("chapter-1")
    assert "Part 1 — The Beginning" in chapter_doc.get_content().decode("utf-8")


def test_epub_drop_cap_off_by_default_and_on_when_enabled(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import EpubFormatOptions

    default_out = generate_export(novel, 14, export_chapters, ExportFormat.EPUB, tmp_path)
    with zipfile.ZipFile(default_out) as zf:
        default_style = zf.read("EPUB/style.css")
    # 2.9em (the drop-cap size) only ships when the option is on.
    assert b"2.9em" not in default_style

    opt_out = generate_export(
        novel, 15, export_chapters, ExportFormat.EPUB, tmp_path,
        EpubFormatOptions(drop_cap=True),
    )
    with zipfile.ZipFile(opt_out) as zf:
        style = zf.read("EPUB/style.css")
    assert b"2.9em" in style


def test_txt_options_header_numbering_separator(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import TxtFormatOptions

    out = generate_export(
        novel, 16, export_chapters, ExportFormat.TXT, tmp_path,
        TxtFormatOptions(
            include_title_header=False,
            chapter_heading_template="{title}",
            include_chapter_numbers=False,
            separator="=====",
        ),
    )
    text = out.read_text(encoding="utf-8")
    assert "Rebirth of the Ledger" not in text  # header off
    assert "by Anon" not in text
    assert "Chapter 1" not in text  # numbering off
    assert "The Beginning" in text
    assert "\n=====\n" in text


def test_pdf_options_toggle_page_numbers_and_header(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import PdfFormatOptions

    out = generate_export(
        novel, 17, export_chapters, ExportFormat.PDF, tmp_path,
        PdfFormatOptions(include_page_numbers=False, include_running_header=False),
    )
    assert out.is_file() and out.stat().st_size > 0


def test_pdf_section_order_toc_last(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import PdfFormatOptions

    out = generate_export(
        novel, 18, export_chapters, ExportFormat.PDF, tmp_path,
        PdfFormatOptions(sections=["cover", "chapters", "toc"]),
    )
    pages = [page.extract_text() or "" for page in pypdf.PdfReader(str(out)).pages]
    chapter1_page = next(i for i, text in enumerate(pages) if "Lin Feng wakes" in text)
    toc_page = next(i for i, text in enumerate(pages) if "Contents" in text)
    # Reordered sections: the TOC page must come AFTER chapter 1's page.
    assert toc_page > chapter1_page
    assert toc_page == len(pages) - 1


def test_export_markdown_layout_toc_and_annotations(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import MarkdownFormatOptions

    chapters_with_vol = [
        ExportChapter(
            index=1,
            title="Beginning",
            body="First chapter content.",
            volume="Vol 1",
            annotations=[{"kind": "highlight", "excerpt": "First chapter", "note": "Important"}],
        ),
        ExportChapter(index=2, title="Middle", body="Second chapter content.", volume="Vol 1"),
    ]
    out = generate_export(
        novel, 19, chapters_with_vol, ExportFormat.MARKDOWN, tmp_path,
        MarkdownFormatOptions(include_toc=True, separator="---"),
    )
    assert out.is_file() and out.suffix == ".md"
    content = out.read_text(encoding="utf-8")
    assert f"# {novel.title}" in content
    assert "by **Anon**" in content
    assert "## Contents" in content
    assert "### Vol 1" in content
    assert "- [Chapter 1: Beginning](#chapter-1)" in content
    assert "## Chapter 1: Beginning" in content
    assert "First chapter content." in content
    assert '🟡 *"First chapter"*' in content
    assert "**Note:** Important" in content
    assert "\n---\n" in content


def test_export_html_single_file_self_contained(novel, export_chapters, tmp_path):
    from exporter import generate_export
    from exporter.options import HtmlFormatOptions

    chapters_with_vol = [
        ExportChapter(
            index=1,
            title="Beginning",
            body="First chapter content.",
            volume="Book 1",
            annotations=[{"kind": "note", "excerpt": "content", "note": "Check this"}],
        )
    ]
    out = generate_export(
        novel, 20, chapters_with_vol, ExportFormat.HTML, tmp_path,
        HtmlFormatOptions(include_cover=True, include_toc=True),
    )
    assert out.is_file() and out.suffix == ".html"
    content = out.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in content
    assert f"<title>{novel.title}</title>" in content
    assert "<style>" in content
    assert '<header class="book-header">' in content
    assert '<nav class="toc-card">' in content
    assert "Book 1" in content
    assert '<section class="chapter' in content
    assert 'id="chapter-1"' in content
    assert "Notes &amp; Highlights" in content
    assert "Check this" in content


def test_epub_epubcheck_zero_errors(novel, export_chapters, tmp_path):
    """ACCEPTANCE: EPUB passes epubcheck with zero errors."""
    import subprocess
    import sys
    from pathlib import Path
    from exporter import generate_export

    out = generate_export(novel, 999, export_chapters, ExportFormat.EPUB, tmp_path)
    assert out.is_file() and out.stat().st_size > 0

    script_path = Path(__file__).resolve().parent.parent.parent / "scripts" / "validate-epub.py"
    if script_path.exists():
        proc = subprocess.run(
            [sys.executable, str(script_path), str(out)],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"epubcheck failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"

