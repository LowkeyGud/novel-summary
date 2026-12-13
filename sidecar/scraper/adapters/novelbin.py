"""NovelBin adapter (novelbin.com / .net / .org).

NovelBin front-ends sit behind Cloudflare and their markup drifts between
deployments: the chapter list is a repeating run of ``<a>`` elements with
``/chapter-<n>`` (rarely ``/chap-<n>``) hrefs inside chapter-list-ish
``<div>`` containers, and some deployments instead embed the chapter list
as a JSON blob in a ``<script>`` tag (the anchors being rendered client-side
from it). The adapter therefore tries, in order:

1. anchors whose resolved path matches ``/chapter-<digits>`` or
   ``/chap-<digits>`` (deduped, DOM order),
2. chapter URLs harvested from inline ``<script>`` JSON blobs (same href
   pattern, titles not recoverable → ``None``),
3. the generic ``parse_toc_html`` fallback.

When every extracted URL carries a numeric ``chapter-N`` id the list is
sorted ascending — NovelBin sometimes renders newest-first, and reading
order must match chapter numbers. Anchor lists are already trusted to be in
reading order otherwise.

Chapter body containers, in order: ``#chr-content`` (their classic id),
``.chr-content``, ``#chapter-content``; then the generic trafilatura path.
"""

from __future__ import annotations

import re
from typing import ClassVar, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from scraper import http
from scraper.base import ChapterContent, ChapterPreview, NovelMeta, SiteAdapter
from scraper.errors import ScrapeError, ScrapeErrorCode
from scraper.toc import guess_novel_title, make_soup, parse_toc_html

__all__ = ["NovelBinAdapter"]

_SITES = ("novelbin.com", "novelbin.net", "novelbin.org")

# Below this many raw characters a site-specific container counts as a miss.
MIN_CONTENT_CHARS = 200

_CONTENT_SELECTORS = ("#chr-content", ".chr-content", "#chapter-content")

# /chapter-12 or /chap-12 anywhere in the URL path
_TOC_HREF_RE = re.compile(r"/chap(?:ter)?-\d", re.IGNORECASE)
_CHAPTER_NUM_RE = re.compile(r"chap(?:ter)?-(\d+)", re.IGNORECASE)
# Quoted string inside a <script> that looks like a chapter URL path/URL
_JSON_URL_RE = re.compile(r"[\"']([^\"']*?/chap(?:ter)?-\d+[^\"']*)[\"']", re.IGNORECASE)


def _matches_site(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    return any(host == site or host.endswith("." + site) for site in _SITES)


def _clean_text(text: str) -> str:
    from scraper.cleaner import clean_text  # lazy: A2 module

    return clean_text(text)


async def _generic_chapter(url: str) -> ChapterContent:
    from scraper.generic import fetch_chapter_generic  # lazy: A2 module

    return await fetch_chapter_generic(url)


def _anchor_text(anchor: Tag) -> Optional[str]:
    text = " ".join(anchor.get_text(" ", strip=True).split())
    return text or None


def _page_title(soup: BeautifulSoup) -> Optional[str]:
    """Chapter title best-effort: first h1, then og:title, else None."""
    h1 = soup.find("h1")
    if h1 is not None:
        text = " ".join(h1.get_text(" ", strip=True).split())
        if text:
            return text
    meta = soup.find("meta", attrs={"property": "og:title"})
    if meta is not None:
        content = meta.get("content")
        if isinstance(content, str) and content.strip():
            return " ".join(content.split())
    return None


def _extract_site_text(soup: BeautifulSoup) -> Optional[str]:
    for selector in _CONTENT_SELECTORS:
        node = soup.select_one(selector)
        if node is None:
            continue
        text = node.get_text(separator="\n")
        if len(text.strip()) >= MIN_CONTENT_CHARS:
            return text
    return None


def _sort_by_chapter_number(pairs: List[Tuple[str, Optional[str]]]) -> List[Tuple[str, Optional[str]]]:
    """Ascending sort by the ``chapter-<n>`` number when EVERY url carries
    one (stable on ties); otherwise the given order is kept."""
    numbers: List[Optional[int]] = []
    for link, _title in pairs:
        match = _CHAPTER_NUM_RE.search(urlsplit(link).path)
        numbers.append(int(match.group(1)) if match else None)
    if pairs and all(n is not None for n in numbers):
        order = sorted(range(len(pairs)), key=lambda i: (numbers[i], i))  # type: ignore[arg-type]
        return [pairs[i] for i in order]
    return pairs


class NovelBinAdapter(SiteAdapter):
    """Adapter for the NovelBin family of novel-reader sites."""

    name: ClassVar[str] = "novelbin"
    sites: ClassVar[tuple[str, ...]] = _SITES

    def detect(self, url: str) -> bool:
        return _matches_site(url)

    async def fetch_toc(self, url: str) -> list[ChapterPreview]:
        html = await http.fetch_html(url)
        soup = make_soup(html)

        # 1. server-rendered chapter anchors
        pairs: List[Tuple[str, Optional[str]]] = []
        seen: set[str] = set()
        for anchor in soup.find_all("a"):
            href = anchor.get("href")
            if not isinstance(href, str) or not href.strip():
                continue
            resolved = urljoin(url, href.strip()).split("#", 1)[0]
            try:
                parts = urlsplit(resolved)
            except ValueError:
                continue
            if parts.scheme.lower() not in ("http", "https"):
                continue
            if not _TOC_HREF_RE.search(parts.path):
                continue
            key = resolved.rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            pairs.append((resolved, _anchor_text(anchor)))
        ordered = _sort_by_chapter_number(pairs)

        # 2. JSON chapter blob(s) embedded in <script> tags
        if not ordered:
            ordered = _chapters_from_json_blobs(soup, url)

        entries = [
            ChapterPreview(chapter_index=i + 1, title=title, url=link)
            for i, (link, title) in enumerate(ordered)
        ]

        # 3. generic tolerant parser
        if not entries:
            entries = parse_toc_html(html, url)
        if not entries:
            raise ScrapeError(
                ScrapeErrorCode.PARSE_ERROR,
                "no chapter links found on NovelBin TOC page",
                url=url,
            )
        return entries

    async def fetch_chapter(self, url: str) -> ChapterContent:
        html = await http.fetch_html(url)
        soup = make_soup(html)
        text = _extract_site_text(soup)
        if text is not None:
            return ChapterContent(
                url=url,
                title=_page_title(soup),
                raw_html=html,
                cleaned_text=_clean_text(text),
            )
        return await _generic_chapter(url)

    async def fetch_metadata(self, url: str) -> Optional[NovelMeta]:
        """Best-effort novel title; any fetch/parse failure yields None."""
        try:
            html = await http.fetch_html(url)
            return NovelMeta(title=guess_novel_title(html))
        except ScrapeError:
            return None


def _chapters_from_json_blobs(soup: BeautifulSoup, base_url: str) -> List[Tuple[str, Optional[str]]]:
    """Harvest ``/chapter-<n>`` URLs from inline scripts (client-rendered
    deployments ship the chapter list as JSON). Titles are not recoverable
    from the blob scan → ``None``."""
    pairs: List[Tuple[str, Optional[str]]] = []
    seen: set[str] = set()
    for script in soup.find_all("script"):
        blob = script.get_text()
        if not blob or "chap" not in blob.lower():
            continue
        for match in _JSON_URL_RE.finditer(blob):
            candidate = urljoin(base_url, match.group(1).strip()).split("#", 1)[0]
            try:
                parts = urlsplit(candidate)
            except ValueError:
                continue
            if parts.scheme.lower() not in ("http", "https"):
                continue
            if not _TOC_HREF_RE.search(parts.path):
                continue
            key = candidate.rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            pairs.append((candidate, None))
    return _sort_by_chapter_number(pairs)
