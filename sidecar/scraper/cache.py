"""Incremental scrape caching (Phase 1-A + Scraper v2 quality flag).

Two responsibilities:

* ``is_cached`` — decide whether a chapter already has usable content so
  the runner can skip it WITHOUT touching the network. A cached chapter is
  one whose ``scrape_status`` is ``SCRAPED`` and whose ``cleaned_text`` is
  non-empty.
* ``save_scraped_content`` — persist one fetched chapter: raw HTML on disk
  (optional), cleaned text + word count + quality flag in the DB, and the
  ``SCRAPED`` status.

Path portability: the DB stores the DATA-DIR-RELATIVE posix path string
``raw/{novel_id}/{chapter_index}.html`` (never the absolute path).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Optional

from contracts.entities import Chapter, ScrapeStatus
from scraper.base import ChapterContent
from scraper.paths import data_dir, raw_chapter_path

if TYPE_CHECKING:
    from db.repository import Repository

__all__ = ["is_cached", "save_scraped_content", "resolve_raw_path"]


def is_cached(chapter: Chapter) -> bool:
    """True when the chapter already has usable scraped content."""
    return chapter.scrape_status == ScrapeStatus.SCRAPED and bool(chapter.cleaned_text)


def save_scraped_content(
    repo: "Repository",
    novel_id: int,
    chapter_index: int,
    content: ChapterContent,
    *,
    store_raw: bool = True,
    quality_flag: Optional[str] = None,
) -> Chapter:
    """Persist one successfully fetched chapter and mark it SCRAPED."""
    rel_path: str | None = None
    if store_raw:
        raw_path = raw_chapter_path(novel_id, chapter_index)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_text(content.raw_html, encoding="utf-8")
        rel_path = f"raw/{novel_id}/{chapter_index}.html"

    repo.upsert_chapter(
        novel_id,
        chapter_index,
        raw_html_path=rel_path,
        cleaned_text=content.cleaned_text,
        word_count=len(content.cleaned_text.split()),
    )
    repo.update_chapter_quality(novel_id, chapter_index, quality_flag)
    return repo.update_chapter_scrape_status(novel_id, chapter_index, ScrapeStatus.SCRAPED)


def resolve_raw_path(stored: str) -> Path:
    """Turn a stored (data-dir-relative posix) raw-HTML path back into an
    absolute path under ``data_dir()``."""
    return data_dir() / stored
