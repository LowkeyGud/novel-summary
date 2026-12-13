"""Novel file importer package (Phase 6)."""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Optional

from contracts.entities import ImportNovelResponse, ScrapeStatus
from db.repository import Repository
from importer.epub_importer import parse_epub_novel
from importer.txt_importer import parse_txt_novel


def _sanitize_slug(name: str) -> str:
    slug = re.sub(r"[^\w\-.]", "_", name)
    return slug[:60]


def import_novel_from_txt(
    repo: Repository,
    raw_bytes: bytes,
    filename: str,
    title_override: Optional[str] = None,
    author_override: Optional[str] = None,
) -> ImportNovelResponse:
    """Import a plain text (.txt) file into the database as a novel with chapters."""
    parsed = parse_txt_novel(raw_bytes, filename)
    title = (title_override or parsed.title or Path(filename).stem).strip()
    author = (author_override or parsed.author or "").strip() or None

    unique_url = f"file://local/{uuid.uuid4().hex[:12]}/{_sanitize_slug(filename)}"
    novel = repo.create_novel(unique_url, title=title, author=author)

    total_words = 0
    for chap in parsed.chapters:
        repo.upsert_chapter(
            novel.id,
            chap.index,
            title=chap.title,
            cleaned_text=chap.text,
        )
        repo.update_chapter_scrape_status(novel.id, chap.index, ScrapeStatus.SCRAPED)
        total_words += chap.word_count

    return ImportNovelResponse(
        novel_id=novel.id,
        title=title,
        author=author,
        chapter_count=len(parsed.chapters),
        total_words=total_words,
    )


def import_novel_from_epub(
    repo: Repository,
    raw_bytes: bytes,
    filename: str,
    title_override: Optional[str] = None,
    author_override: Optional[str] = None,
) -> ImportNovelResponse:
    """Import an EPUB (.epub) file into the database as a novel with chapters and cover."""
    parsed = parse_epub_novel(raw_bytes, filename)
    title = (title_override or parsed.title or Path(filename).stem).strip()
    author = (author_override or parsed.author or "").strip() or None

    unique_url = f"file://local/{uuid.uuid4().hex[:12]}/{_sanitize_slug(filename)}"
    novel = repo.create_novel(unique_url, title=title, author=author, language=parsed.language or "en")

    # Save cover if present
    if parsed.cover_bytes:
        try:
            import covers

            cover_path = covers.save_cover_bytes(
                parsed.cover_bytes, parsed.cover_filename or "cover.jpg", novel.id
            )
            repo.update_novel(novel.id, cover_path=str(cover_path))
        except Exception:
            pass  # Non-fatal if cover format cannot be decoded

    total_words = 0
    for chap in parsed.chapters:
        repo.upsert_chapter(
            novel.id,
            chap.index,
            title=chap.title,
            cleaned_text=chap.text,
        )
        repo.update_chapter_scrape_status(novel.id, chap.index, ScrapeStatus.SCRAPED)
        total_words += chap.word_count

    return ImportNovelResponse(
        novel_id=novel.id,
        title=title,
        author=author,
        chapter_count=len(parsed.chapters),
        total_words=total_words,
    )


import_txt_novel = import_novel_from_txt
import_epub_novel = import_novel_from_epub
