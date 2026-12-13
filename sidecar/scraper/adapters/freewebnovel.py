"""FreeWebNovel adapter (freewebnovel.com) — paginated server-rendered TOC.

Chapter discovery supports BOTH methods, per spec:

* **TOC pages** (primary): the novel page's ``#indexListPage`` element
  declares its pagination as data attributes (``data-page-size``,
  ``data-total-page``, ``data-total-chapters``). Every page ``?page=N``
  server-renders the same "latest releases" block plus that page's 40-chapter
  chunk, newest-first. All pages are fetched, chapter links are parsed, then
  the list is de-duplicated by the chapter NUMBER in the URL (the "Read
  first" pin collapses into the titled entry for the same chapter) and
  sorted ascending — ``chapter_index`` therefore matches the real chapter
  numbers, which is what job ranges key off.
* **Increment fallback**: chapter URLs are ``<novel>/chapter-<N>`` — when
  the TOC pages yield nothing (JS shell, redirect, unexpected layout),
  chapter URLs are probed by incrementing N and verified by actually
  fetching each page (bounded by a probe cap; discovery stops after
  consecutive misses). Titles come from the page ``<title>``.

Chapter bodies use the generic trafilatura path (verified live: chapter-1
yields ~30k chars of story text).
"""

from __future__ import annotations

import re
from typing import ClassVar, Dict, Optional, Tuple
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from scraper import http
from scraper.base import ChapterContent, ChapterPreview, NovelMeta, SiteAdapter
from scraper.errors import ScrapeError, ScrapeErrorCode
from scraper.toc import guess_novel_title, make_soup

__all__ = ["FreeWebNovelAdapter"]

_SITES = ("freewebnovel.com",)

#: Chapter URL shape: ``/novel/<slug>/chapter-<digits>``.
_CHAPTER_NUM_RE = re.compile(r"/chapter-(\d+)/?(?:[?#].*)?$")

#: A real chapter title from the listing ("Chapter 12: Mutagen") vs. pins
#: like "Read first".
_GOOD_TITLE_RE = re.compile(r"^chapter\s*\d+", re.IGNORECASE)

#: Runaway guards.
_MAX_TOC_PAGES = 500
_INCREMENT_LIMIT = 500
_INCREMENT_MAX_MISSES = 3


def _matches_site(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    return any(host == site or host.endswith("." + site) for site in _SITES)


def _chapter_number(url: str) -> Optional[int]:
    """The ``<digits>`` of a ``/chapter-<digits>`` path, else None."""
    match = _CHAPTER_NUM_RE.search(urlsplit(url).path or "")
    return int(match.group(1)) if match else None


def _novel_base(url: str) -> str:
    """The novel page URL: a chapter URL folds back to its novel page."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    path = re.sub(r"/chapter-\d+/?$", "", parts.path or "").rstrip("/")
    return f"{parts.scheme}://{parts.netloc}{path}" if path else url


def _entry_title(anchor_text: Optional[str], title_attr: Optional[str]) -> Optional[str]:
    """Prefer the ``title`` attribute, then the anchor text."""
    for candidate in (title_attr, anchor_text):
        if candidate:
            collapsed = " ".join(candidate.split())
            if collapsed:
                return collapsed
    return None


class FreeWebNovelAdapter(SiteAdapter):
    """freewebnovel.com — server-rendered pages, ``?page=N`` TOC pagination."""

    name: ClassVar[str] = "freewebnovel"
    sites: ClassVar[tuple[str, ...]] = _SITES

    def detect(self, url: str) -> bool:
        return _matches_site(url)

    # -- TOC -----------------------------------------------------------------

    async def fetch_toc(self, url: str) -> list[ChapterPreview]:
        base = _novel_base(url)
        entries = await self._toc_from_pages(base)
        if not entries:
            entries = await self._toc_by_increment(base)
        if not entries:
            raise ScrapeError(
                ScrapeErrorCode.PARSE_ERROR,
                "no chapter links found on TOC page",
                url=url,
            )
        return entries

    async def _toc_from_pages(self, base: str) -> list[ChapterPreview]:
        """All pages of the server-rendered index list, sorted ascending."""
        from scraper.progress import set_progress

        found: Dict[int, Tuple[Optional[str], str]] = {}
        total_pages = 1
        for page in range(1, _MAX_TOC_PAGES + 1):
            page_url = base if page == 1 else f"{base}?page={page}"
            set_progress(
                base,
                phase="toc",
                message=f"Reading table of contents page {page}…",
                page=page,
                total=total_pages if total_pages > 1 else None,
            )
            try:
                html = await http.fetch_html(page_url)
            except ScrapeError:
                if page == 1:
                    return []  # even the novel page is unreachable — no TOC
                break  # pagination ended early; keep what we have
            meta = _index_meta(html)
            if meta["total_page"]:
                total_pages = max(total_pages, meta["total_page"])
            links = _collect_chapter_links(html, base)
            if not links and page > 1:
                break
            for number, title, href in links:
                existing = found.get(number)
                if existing is None or _better_title(title, existing[0]):
                    found[number] = (title, href)
            if page >= total_pages:
                break
        if found:
            from scraper.progress import set_progress as _sp

            _sp(base, phase="toc", message=f"Found {len(found)} chapters", page=total_pages, total=total_pages)
        if not found:
            return []
        return [
            ChapterPreview(chapter_index=idx, title=title, url=href)
            for idx, (title, href) in enumerate(
                (found[n] for n in sorted(found)), start=1
            )
        ]

    async def _toc_by_increment(self, base: str) -> list[ChapterPreview]:
        """Method A: probe ``/chapter-N`` for N = 1, 2, 3… (bounded).

        Stops after ``_INCREMENT_MAX_MISSES`` consecutive failures (a novel
        with chapters 1..K ends when K+1 404s) or at ``_INCREMENT_LIMIT``.
        """
        from scraper.progress import set_progress

        entries: list[ChapterPreview] = []
        misses = 0
        for number in range(1, _INCREMENT_LIMIT + 1):
            set_progress(
                base,
                phase="increment",
                message=f"Probing chapter {number} by URL…",
                page=number,
            )
            url = f"{base}/chapter-{number}"
            try:
                html = await http.fetch_html(url)
            except ScrapeError:
                misses += 1
                if misses >= _INCREMENT_MAX_MISSES:
                    break
                continue
            misses = 0
            entries.append(
                ChapterPreview(
                    chapter_index=len(entries) + 1,
                    title=_chapter_page_title(html) or f"Chapter {number}",
                    url=url,
                )
            )
        return entries

    # -- chapter / metadata ---------------------------------------------------

    async def fetch_chapter(self, url: str) -> ChapterContent:
        from scraper.generic import fetch_chapter_generic  # lazy: sibling module

        return await fetch_chapter_generic(url)

    async def fetch_metadata(self, url: str) -> Optional[NovelMeta]:
        try:
            html = await http.fetch_html(_novel_base(url))
            return NovelMeta(title=guess_novel_title(html))
        except ScrapeError:
            return None


# ---------------------------------------------------------------------------
# Parsing helpers (pure functions)
# ---------------------------------------------------------------------------


def _index_meta(html: str) -> Dict[str, Optional[int]]:
    """``data-total-page`` / ``data-total-chapters`` off ``#indexListPage``."""
    soup = make_soup(html)
    holder = soup.find(id="indexListPage")
    out: Dict[str, Optional[int]] = {"total_page": None, "total_chapters": None}
    if holder is None:
        return out
    for key in out:
        raw = holder.get(f"data-{key.replace('_', '-')}")
        if isinstance(raw, str) and raw.isdigit():
            out[key] = int(raw)
    return out


def _collect_chapter_links(html: str, base_url: str) -> list[Tuple[int, Optional[str], str]]:
    """(number, title, absolute_url) for every chapter link on one page.

    Uses the ``title`` attribute when present (``Chapter 2: Mutagen``), else
    the anchor text; anchors without a ``/chapter-<digits>`` href are skipped.
    """
    soup: BeautifulSoup = make_soup(html)
    collected: list[Tuple[int, Optional[str], str]] = []
    for anchor in soup.find_all("a"):
        href = anchor.get("href")
        if not isinstance(href, str):
            continue
        resolved = href.strip()
        if not resolved.startswith("http"):
            from urllib.parse import urljoin

            resolved = urljoin(base_url, resolved)
        number = _chapter_number(resolved)
        if number is None:
            continue
        title_attr = anchor.get("title")
        title = _entry_title(
            anchor.get_text(" ", strip=True),
            title_attr if isinstance(title_attr, str) else None,
        )
        collected.append((number, title, resolved.split("#", 1)[0]))
    return collected


def _better_title(new: Optional[str], old: Optional[str]) -> bool:
    """Prefer a real chapter title over a pin/stub ("Read first")."""
    if _GOOD_TITLE_RE.match(new or ""):
        return not _GOOD_TITLE_RE.match(old or "")
    if old is None and new is not None:
        return True
    return False


def _chapter_page_title(html: str) -> Optional[str]:
    """``Chapter N: …`` from a chapter page's ``<title>``/``<h1>``.

    Page titles look like ``"Novel - Chapter 12: Mutagen - Free Web Novel"``;
    the dash-separated segment that starts with ``chapter`` is the title.
    """
    soup = make_soup(html)
    candidates: list[Optional[str]] = []
    title_tag = soup.find("title")
    if title_tag is not None:
        candidates.append(title_tag.get_text(" ", strip=True))
    h1 = soup.find("h1")
    if h1 is not None:
        candidates.append(h1.get_text(" ", strip=True))
    for candidate in candidates:
        for segment in (candidate or "").split(" - "):
            if _GOOD_TITLE_RE.match(segment.strip()):
                return segment.strip()
    return None
