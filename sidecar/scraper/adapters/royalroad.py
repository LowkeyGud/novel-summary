"""RoyalRoad adapter (royalroad.com).

TOC: fiction pages render the chapter list as a table inside
``<div id="chapters">``; chapter links carry ``/chapter/`` in their path
(``/fiction/<id>/<slug>/chapter/<cid>[/<slug>]``). Parsing prefers that
container, falls back to any ``/chapter/`` link on the page (some layouts
wrap the list differently), then to the generic ``parse_toc_html``.

Chapter body: ``<div class="chapter-content">``; when that node is missing
or nearly empty the page's main ``.container`` text is used, and only then
does the adapter defer to the generic trafilatura extractor (A2). Author
notes live outside ``.chapter-content`` on real pages, so container
selection already excludes most of them; ``scraper.cleaner`` handles the rest.

RoyalRoad is behind Cloudflare at times; fetch errors surface as classified
``ScrapeError`` (the headed persistent-profile browser is the remediation
path, per the frozen ``scraper.browser`` policy).
"""

from __future__ import annotations

from typing import ClassVar, Optional
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from scraper import http
from scraper.base import ChapterContent, ChapterPreview, NovelMeta, SiteAdapter
from scraper.errors import ScrapeError, ScrapeErrorCode
from scraper.toc import guess_novel_title, make_soup, parse_toc_html

__all__ = ["RoyalRoadAdapter"]

# Below this many raw characters a site-specific container counts as a miss.
MIN_CONTENT_CHARS = 200

_CONTENT_SELECTORS = (".chapter-content", ".container")


def _matches_site(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    return any(host == site or host.endswith("." + site) for site in _SITES)


_SITES = ("royalroad.com",)


def _registrar_host(host: str) -> str:
    """Host without a leading ``www.`` so ``royalroad.com`` and
    ``www.royalroad.com`` compare equal."""
    return host[4:] if host.startswith("www.") else host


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
    """First known content container holding a real chapter body."""
    for selector in _CONTENT_SELECTORS:
        node = soup.select_one(selector)
        if node is None:
            continue
        text = node.get_text(separator="\n")
        if len(text.strip()) >= MIN_CONTENT_CHARS:
            return text
    return None


class RoyalRoadAdapter(SiteAdapter):
    """Adapter for royalroad.com fiction pages and chapter pages."""

    name: ClassVar[str] = "royalroad"
    sites: ClassVar[tuple[str, ...]] = _SITES

    def detect(self, url: str) -> bool:
        return _matches_site(url)

    async def fetch_toc(self, url: str) -> list[ChapterPreview]:
        html = await http.fetch_html(url)
        soup = make_soup(html)
        host = _registrar_host((urlsplit(url).hostname or "").lower())

        anchors: list[Tag] = []
        container = soup.select_one("#chapters")
        if container is not None:
            anchors = [
                a for a in container.select("a[href*='chapter/']")
                if isinstance(a.get("href"), str) and a.get("href").strip()
            ]
        if not anchors:
            # Fallback: any /chapter/ link anywhere on the fiction page.
            anchors = [
                a for a in soup.select("a[href*='chapter/']")
                if isinstance(a.get("href"), str) and a.get("href").strip()
            ]

        entries: list[ChapterPreview] = []
        seen: set[str] = set()
        for anchor in anchors:
            href = (anchor.get("href") or "").strip()
            resolved = urljoin(url, href).split("#", 1)[0]
            try:
                parts = urlsplit(resolved)
            except ValueError:
                continue
            if parts.scheme.lower() not in ("http", "https"):
                continue
            # RR chapters live on the same site as the fiction page; this
            # drops cross-site "mirror" links and ads.
            if _registrar_host((parts.hostname or "").lower()) != host:
                continue
            if "/chapter/" not in parts.path.lower():
                continue
            key = resolved.rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            entries.append(
                ChapterPreview(
                    chapter_index=len(entries) + 1,
                    title=_anchor_text(anchor),
                    url=resolved,
                )
            )

        if not entries:
            # Last resort: the tolerant generic parser (odd markup, or a
            # layout where the chapter list is neither #chapters nor
            # /chapter/ links).
            entries = parse_toc_html(html, url)
        if not entries:
            raise ScrapeError(
                ScrapeErrorCode.PARSE_ERROR,
                "no chapter links found on RoyalRoad TOC page",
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
        """Best-effort novel title (og:title / h1 / <title> via the generic
        heuristic). Any fetch/parse failure yields ``None`` — metadata is
        never allowed to fail an add-novel flow."""
        try:
            html = await http.fetch_html(url)
            return NovelMeta(title=guess_novel_title(html))
        except ScrapeError:
            return None
