"""Site adapter interfaces and DTOs for Scraper v2.

``NovelAdapter`` is the Phase 1-A ABC kept intact for existing tests/fakes.
``SiteAdapter`` extends ``NovelAdapter`` with the Scraper v2 interface:

* ``detect(url) -> bool`` (aliased to ``can_handle(url)``)
* ``fetch_toc(url) -> list[ChapterPreview]``
* ``fetch_chapter(url) -> ChapterContent``
* ``next_page_url(html, current_url) -> Optional[str]`` (multi-page chapters)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar, Optional

from pydantic import BaseModel, Field


class ChapterPreview(BaseModel):
    """One entry of a novel's table of contents."""

    chapter_index: int = Field(ge=1, description="1-based TOC order")
    title: Optional[str] = None
    url: str
    volume: Optional[str] = None
    source_chapter_num: Optional[int] = None
    part_label: Optional[str] = None


class NovelMeta(BaseModel):
    """Best-effort novel metadata scraped alongside the TOC."""

    title: Optional[str] = None
    author: Optional[str] = None
    cover_url: Optional[str] = None


class ChapterContent(BaseModel):
    """The result of fetching one chapter."""

    url: str
    title: Optional[str] = None
    raw_html: str
    cleaned_text: str
    quality_flag: Optional[str] = None


class NovelAdapter(ABC):
    """Base abstract site adapter."""

    name: ClassVar[str] = "abstract"
    sites: ClassVar[tuple[str, ...]] = ()

    @abstractmethod
    async def fetch_toc(self, url: str) -> list[ChapterPreview]:
        """Fetch and parse the table of contents, in reading order."""

    @abstractmethod
    async def fetch_chapter(self, url: str) -> ChapterContent:
        """Fetch one chapter page and return raw HTML + cleaned text."""

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Whether this adapter knows how to scrape ``url``."""

    async def fetch_metadata(self, url: str) -> Optional[NovelMeta]:
        """Optional: novel title/author/cover. Default: not available."""
        return None


class SiteAdapter(NovelAdapter):
    """Scraper v2 adapter interface (inspired by lightnovel-crawler & WebToEpub)."""

    @abstractmethod
    def detect(self, url: str) -> bool:
        """Return True if this adapter handles ``url``."""

    def can_handle(self, url: str) -> bool:
        return self.detect(url)

    def next_page_url(self, html: str, current_url: str) -> Optional[str]:
        """Return the URL of the next sub-page of a multi-page chapter, if any."""
        return None
