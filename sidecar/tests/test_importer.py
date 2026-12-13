"""Tests for importing EPUB and TXT novel files into the database (Phase 6)."""

from __future__ import annotations

import io
from pathlib import Path

from ebooklib import epub
from fastapi.testclient import TestClient
from PIL import Image

AUTH = {"Authorization": "Bearer test-token"}


def _create_sample_epub(tmp_path: Path) -> bytes:
    book = epub.EpubBook()
    book.set_identifier("sample-epub-1234")
    book.set_title("Sword of the West")
    book.set_language("en")
    book.add_author("Jane Author")

    # Add sample cover image
    img_buf = io.BytesIO()
    img = Image.new("RGB", (60, 90), color=(0, 128, 255))
    img.save(img_buf, format="JPEG")
    cover_data = img_buf.getvalue()
    book.set_cover("cover.jpg", cover_data)

    # Chapters
    c1 = epub.EpubHtml(title="The Crossing", file_name="chap_01.xhtml", lang="en")
    c1.set_content(
        "<html><body><h1>The Crossing</h1><p>The wind howled across the frozen mountain ridge.</p><p>Marcus kept his grip firmly on the steel hilt.</p></body></html>"
    )
    book.add_item(c1)

    c2 = epub.EpubHtml(title="The Fortress", file_name="chap_02.xhtml", lang="en")
    c2.set_content(
        "<html><body><h1>The Fortress</h1><p>Stone walls reached into the gray clouds above.</p><p>Inside the fortress courtyard, sentinels stood guard.</p></body></html>"
    )
    book.add_item(c2)

    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]

    out_file = tmp_path / "temp_book.epub"
    epub.write_epub(str(out_file), book)
    return out_file.read_bytes()


def test_import_txt_novel_with_chapter_headings(client: TestClient, repo):
    txt_content = """Title: The Starry Crown
Author: Robert Vance

Chapter 1: The Awakening
The night was calm and stars shone brightly over the valley.
A quiet bell sounded from the distant watchtower.

Chapter 2: The Journey Begins
At dawn, the caravan departed through the southern gate.
Dust rose behind the wooden wheels as travelers set out.
"""
    files = {"file": ("starry_crown.txt", txt_content.encode("utf-8"), "text/plain")}
    resp = client.post("/api/novels/import/txt", files=files, headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "The Starry Crown"
    assert body["author"] == "Robert Vance"
    assert body["chapter_count"] == 2
    assert body["total_words"] > 0
    novel_id = body["novel_id"]

    # Verify chapters in repo
    chapters = repo.get_chapters(novel_id)
    assert len(chapters) == 2
    assert chapters[0].title == "Chapter 1: The Awakening"
    assert "night was calm" in chapters[0].cleaned_text
    assert chapters[0].scrape_status == "SCRAPED"
    assert chapters[0].summary_status == "PENDING"

    assert chapters[1].title == "Chapter 2: The Journey Begins"
    assert "caravan departed" in chapters[1].cleaned_text


def test_import_txt_novel_fallback_chunking(client: TestClient, repo):
    # Plain text without explicit "Chapter" headings
    long_para = "This is a continuous narrative about an uncharted land. " * 100
    txt_content = f"{long_para}\n\n{long_para}\n\n{long_para}"

    files = {"file": ("uncharted_realm.txt", txt_content.encode("utf-8"), "text/plain")}
    resp = client.post(
        "/api/novels/import/txt",
        files=files,
        data={"title": "Uncharted Realm", "author": "Anonymous"},
        headers=AUTH,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "Uncharted Realm"
    assert body["author"] == "Anonymous"
    assert body["chapter_count"] >= 1

    chapters = repo.get_chapters(body["novel_id"])
    assert len(chapters) >= 1
    assert chapters[0].scrape_status == "SCRAPED"


def test_import_epub_novel(client: TestClient, repo, tmp_path: Path):
    epub_bytes = _create_sample_epub(tmp_path)

    files = {"file": ("sword_of_west.epub", epub_bytes, "application/epub+zip")}
    resp = client.post("/api/novels/import/epub", files=files, headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "Sword of the West"
    assert body["author"] == "Jane Author"
    assert body["chapter_count"] == 2
    novel_id = body["novel_id"]

    # Verify chapters in repo
    chapters = repo.get_chapters(novel_id)
    assert len(chapters) == 2
    assert chapters[0].title == "The Crossing"
    assert "frozen mountain ridge" in chapters[0].cleaned_text
    assert chapters[0].scrape_status == "SCRAPED"
    assert chapters[0].summary_status == "PENDING"

    assert chapters[1].title == "The Fortress"
    assert "Stone walls reached" in chapters[1].cleaned_text

    # Verify cover was saved
    novel = repo.get_novel(novel_id)
    assert novel is not None
    assert novel.cover_path is not None
    assert Path(novel.cover_path).is_file()
