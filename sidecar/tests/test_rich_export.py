"""Tests for the RICH EXPORT path (``chapters.summary_html`` → EPUB/PDF/reader).

Covers:
* EPUB: rich HTML embedded as the chapter body, the chapter document still
  parses as XML (EPUB XHTML requirement), the rich stylesheet ships, and the
  plain-text fallback still applies for chapters without ``summary_html``;
* PDF: WeasyPrint renders the rich fragment (headings/bold appear in the
  extracted text) and the fallback path is unchanged;
* TXT: ignores rich HTML (plain body text only);
* schema migration v1 → v2 (ALTER TABLE ... ADD COLUMN summary_html) applied
  in place to an old database;
* GET /api/summaries serves the sanitized rich HTML for the in-app reader.
"""

from __future__ import annotations

import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile

import pytest
from fastapi.testclient import TestClient

from contracts.entities import ExportFormat, Novel
from exporter import ExportChapter, generate_export

from tests.test_exporter import AUTH, CHAPTERS, NOVEL_AUTHOR, NOVEL_TITLE, _squash

RICH_HTML = (
    "<h3>Key beats</h3>"
    "<p>Lin Feng <strong>finds the ledger</strong> &amp; reads a name.</p>"
    "<ul><li>One ruled line</li><li>A <em>whisper</em></li></ul>"
    "<blockquote><p>The gate listens.</p></blockquote>"
    "<hr />"
    "<table><tr><th>Sign</th><td>rusted</td></tr></table>"
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def rich_novel(repo):
    """Novel whose chapters carry rich HTML summaries."""
    created = repo.create_novel(
        "https://example.com/novel/rich-export", title=NOVEL_TITLE, author=NOVEL_AUTHOR
    )
    for idx, (title, body) in CHAPTERS.items():
        repo.upsert_chapter(created.id, idx, title=title, cleaned_text=f"original text {idx}")
        repo.update_chapter_summary(created.id, idx, body, summary_html=RICH_HTML)
    return created


def _novel_model(repo_novel) -> Novel:
    return Novel(
        id=repo_novel.id,
        title=repo_novel.title,
        author=repo_novel.author,
        source_url=repo_novel.source_url,
        language=repo_novel.language,
        created_at=repo_novel.created_at,
        updated_at=repo_novel.updated_at,
    )


def _epub_bytes(chapters: list[ExportChapter], tmp_path):
    novel = Novel(
        id=1, title=NOVEL_TITLE, author=NOVEL_AUTHOR, source_url="https://example.com/x",
        created_at="now", updated_at="now",
    )
    return generate_export(novel, 1, chapters, ExportFormat.EPUB, tmp_path)


def _chapter_document(epub_path, chapter_index: int) -> str:
    """The XHTML text of one chapter document, from the shipped zip bytes
    (ebooklib writes the OPF dir contents under an ``EPUB/`` prefix)."""
    with zipfile.ZipFile(epub_path) as book:
        return book.read(f"EPUB/text/chapter-{chapter_index}.xhtml").decode("utf-8")


# ---------------------------------------------------------------------------
# EPUB rich path
# ---------------------------------------------------------------------------


def test_epub_embeds_rich_html_as_chapter_body(tmp_path):
    chapters = [
        ExportChapter(index=1, title=CHAPTERS[1][0], body=CHAPTERS[1][1], body_html=RICH_HTML)
    ]
    doc = _chapter_document(_epub_bytes(chapters, tmp_path), 1)
    assert 'rich-body' in doc  # wrapper div survives ebooklib's re-serialization
    assert "<h3>Key beats</h3>" in doc
    assert "<strong>finds the ledger</strong>" in doc
    assert "&amp;" in doc  # entities stay escaped
    assert "<ul><li>One ruled line</li><li>A <em>whisper</em></li></ul>" in doc


def test_epub_chapter_document_is_valid_xml_with_rich_html(tmp_path):
    """EPUB XHTML must parse as XML — the sanitizer's XHTML output guarantees it."""
    chapters = [
        ExportChapter(index=1, title=CHAPTERS[1][0], body=CHAPTERS[1][1], body_html=RICH_HTML)
    ]
    doc = _chapter_document(_epub_bytes(chapters, tmp_path), 1)
    ET.fromstring(doc)  # raises on malformed XML


def test_epub_rich_html_is_sanitized_at_export_time(tmp_path):
    """A hand-edited DB row carrying raw junk HTML is re-sanitized on export."""
    dirty = '<p onclick="evil()">safe text</p><script>alert(1)</script><p>more</p>'
    chapters = [ExportChapter(index=1, title="T", body="fallback", body_html=dirty)]
    doc = _chapter_document(_epub_bytes(chapters, tmp_path), 1)
    assert "onclick" not in doc
    assert "alert" not in doc
    assert "safe text" in doc and "more" in doc


def test_epub_without_rich_html_falls_back_to_paragraphs(tmp_path):
    chapters = [
        ExportChapter(index=1, title=CHAPTERS[1][0], body=CHAPTERS[1][1], body_html=None)
    ]
    doc = _chapter_document(_epub_bytes(chapters, tmp_path), 1)
    assert "rich-body" not in doc
    assert f"<p>{CHAPTERS[1][1].split(chr(10) + chr(10))[0]}</p>" in doc


def test_epub_empty_rich_html_falls_back_to_paragraphs(tmp_path):
    chapters = [ExportChapter(index=1, title="T", body="Para one.\n\nPara two.", body_html="  ")]
    doc = _chapter_document(_epub_bytes(chapters, tmp_path), 1)
    assert "rich-body" not in doc
    assert "<p>Para one.</p>" in doc


# ---------------------------------------------------------------------------
# PDF rich path
# ---------------------------------------------------------------------------


def test_pdf_renders_rich_html(tmp_path):
    pypdf = pytest.importorskip("pypdf")
    novel = Novel(
        id=1, title=NOVEL_TITLE, author=NOVEL_AUTHOR, source_url="https://example.com/x",
        created_at="now", updated_at="now",
    )
    chapters = [
        ExportChapter(index=1, title=CHAPTERS[1][0], body=CHAPTERS[1][1], body_html=RICH_HTML)
    ]
    out = generate_export(novel, 1, chapters, ExportFormat.PDF, tmp_path)
    text = "".join(page.extract_text() or "" for page in pypdf.PdfReader(str(out)).pages)
    squashed = _squash(text)
    assert "KEYBEATS" in squashed  # the rich heading rendered
    assert "LEDGER" in squashed  # bold run rendered
    assert "THEGATELISTENS" in squashed  # blockquote rendered


def test_pdf_without_rich_html_still_paragraph_renders(tmp_path):
    pypdf = pytest.importorskip("pypdf")
    novel = Novel(
        id=1, title=NOVEL_TITLE, author=NOVEL_AUTHOR, source_url="https://example.com/x",
        created_at="now", updated_at="now",
    )
    chapters = [
        ExportChapter(index=1, title=CHAPTERS[1][0], body=CHAPTERS[1][1], body_html=None)
    ]
    out = generate_export(novel, 1, chapters, ExportFormat.PDF, tmp_path)
    text = "".join(page.extract_text() or "" for page in pypdf.PdfReader(str(out)).pages)
    assert "Lin Feng wakes in a broken world." in text


# ---------------------------------------------------------------------------
# TXT ignores rich HTML
# ---------------------------------------------------------------------------


def test_txt_ignores_rich_html(tmp_path):
    novel = Novel(
        id=1, title=NOVEL_TITLE, author=NOVEL_AUTHOR, source_url="https://example.com/x",
        created_at="now", updated_at="now",
    )
    chapters = [
        ExportChapter(index=1, title="T", body=CHAPTERS[1][1], body_html=RICH_HTML)
    ]
    out = generate_export(novel, 1, chapters, ExportFormat.TXT, tmp_path)
    text = out.read_text(encoding="utf-8")
    assert "<h3>" not in text and "rich-body" not in text
    assert "Lin Feng wakes in a broken world." in text


# ---------------------------------------------------------------------------
# Schema migration v1 → v2
# ---------------------------------------------------------------------------


def _make_v1_database(path) -> None:
    """A faithful v1 database: the OLD chapters table (no summary_html) plus
    one row, stamped user_version = 1 like the frozen script does."""
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE novels (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          title TEXT NOT NULL,
          author TEXT,
          source_url TEXT NOT NULL UNIQUE,
          cover_path TEXT,
          language TEXT DEFAULT 'en',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE chapters (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          novel_id INTEGER NOT NULL REFERENCES novels(id),
          chapter_index INTEGER NOT NULL,
          title TEXT,
          source_url TEXT,
          raw_html_path TEXT,
          cleaned_text TEXT,
          word_count INTEGER,
          scrape_status TEXT NOT NULL DEFAULT 'PENDING',
          summary_status TEXT NOT NULL DEFAULT 'PENDING',
          summary_text TEXT,
          summarized_at TEXT,
          error_code TEXT,
          error_message TEXT,
          UNIQUE(novel_id, chapter_index)
        );
        INSERT INTO novels (title, source_url) VALUES ('Legacy', 'https://example.com/legacy');
        INSERT INTO chapters (novel_id, chapter_index, title, summary_text)
          VALUES (1, 1, 'Old chapter', 'old plain summary');
        """
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()


def test_migration_upgrades_v1_database_in_place(tmp_path):
    from db.connection import SCHEMA_VERSION, init_db
    from db.repository import Repository

    path = tmp_path / "legacy.db"
    _make_v1_database(path)

    init_db(path)  # runs the v1 → v2 → v3 migration steps
    conn = sqlite3.connect(str(path))
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    columns = {row[1] for row in conn.execute("PRAGMA table_info(chapters)").fetchall()}
    annotations = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='reader_annotations'"
    ).fetchone()[0]
    conn.close()
    assert version == SCHEMA_VERSION == 10
    assert "summary_html" in columns
    assert annotations == 1  # the v3 reader_annotations table exists too

    # The migrated database is fully usable through the repository: the old
    # row survives, and summaries with rich HTML can now be stored.
    repo = Repository(path)
    chapters = repo.get_chapters(1)
    assert [c.chapter_index for c in chapters] == [1]
    assert chapters[0].summary_text == "old plain summary"
    assert chapters[0].summary_html is None
    repo.update_chapter_summary(1, 1, "updated", summary_html="<p>rich</p>")
    updated = repo.get_chapters(1)[0]
    assert updated.summary_html == "<p>rich</p>"


def test_init_db_is_idempotent_after_migration(tmp_path):
    from db.connection import init_db

    path = tmp_path / "legacy.db"
    _make_v1_database(path)
    init_db(path)
    init_db(path)  # second startup: no-op, must not re-ALTER or raise
    conn = sqlite3.connect(str(path))
    columns = [row[1] for row in conn.execute("PRAGMA table_info(chapters)").fetchall()]
    conn.close()
    assert columns.count("summary_html") == 1  # not duplicated


def test_fresh_database_has_summary_html_column(tmp_path):
    from db.connection import init_db

    path = tmp_path / "fresh.db"
    init_db(path)
    conn = sqlite3.connect(str(path))
    columns = {row[1] for row in conn.execute("PRAGMA table_info(chapters)").fetchall()}
    conn.close()
    assert "summary_html" in columns


# ---------------------------------------------------------------------------
# GET /api/summaries — the in-app reader's data
# ---------------------------------------------------------------------------


def test_get_summary_returns_sanitized_rich_html(repo, client):
    novel = repo.create_novel("https://example.com/novel/reader", title="Reader")
    repo.upsert_chapter(novel.id, 1, title="One", cleaned_text="x")
    repo.update_chapter_summary(
        novel.id, 1, "plain", summary_html='<p><strong>rich</strong><script>bad()</script></p>'
    )
    response = client.get(
        f"/api/summaries/{novel.id}/1", headers=AUTH
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["summary_html"] == "<p><strong>rich</strong></p>"
    assert payload["summary_text"] == "plain"


def test_get_summary_null_html_for_plain_chapters(repo, client):
    novel = repo.create_novel("https://example.com/novel/reader2", title="Reader2")
    repo.upsert_chapter(novel.id, 5, title="Five", cleaned_text="x")
    repo.update_chapter_summary(novel.id, 5, "old school")
    response = client.get(f"/api/summaries/{novel.id}/5", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["summary_html"] is None
