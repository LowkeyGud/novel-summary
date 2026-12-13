"""WebNovel adapter (webnovel.com) — JS-heavy site.

TOC: the httpx-fetched page is frequently a JS shell carrying only a
handful of static anchors. The adapter parses whatever httpx returns and,
when fewer than five chapter-like links come back (or Cloudflare blocked
the plain fetch), re-renders the page through the headed persistent-profile
browser (``scraper.browser.get_browser_session().render_html`` — imported
lazily; tests stub the session instead of launching anything). Chapter URLs
end in a pure numeric chapter id (``/book/<id>/<slug>/<chapter-id>``), which
the generic parser's trailing-digits rule recognizes.

Chapter body containers, in order: ``.cha-words``, ``.j_chapter``,
``[class*='chapter-content']``; then the generic trafilatura path. Locked /
paywalled chapters render a gate stub ("Unlock this chapter", "Fastest
Unlock", "Power stones") with almost no story text — that combination is
surfaced as ``EMPTY_CONTENT`` (never a parse error) instead of feeding a
two-line ad to the summarizer.
"""

from __future__ import annotations

from typing import ClassVar, Optional
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from scraper import http
from scraper.base import ChapterContent, ChapterPreview, NovelMeta, SiteAdapter
from scraper.errors import ScrapeError, ScrapeErrorCode
from scraper.toc import guess_novel_title, make_soup, parse_toc_html

__all__ = ["WebNovelAdapter"]

_SITES = ("webnovel.com",)

# Below this many raw characters a site-specific container counts as a miss.
MIN_CONTENT_CHARS = 200

_CONTENT_SELECTORS = (".cha-words", ".j_chapter", "[class*='chapter-content']")

# A JS shell with fewer chapter-like links than this triggers the browser
# render fallback.
_BROWSER_FALLBACK_MIN_LINKS = 5

# A locked-chapter stub carries the gate text and almost no story text;
# generous headroom (a real chapter is 1000+ words).
_GATE_MAX_WORDS = 150
_GATE_MARKERS = ("fastest unlock", "power stones", "unlock", "spirit stones")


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


def _looks_paywalled(text: str) -> bool:
    """Locked-chapter gate text: paywall markers with almost no story text.

    Short text alone is not enough (very short legitimate chapters exist);
    a marker alone is not enough ("unlock" appears in prose). Both together
    mean paywall.
    """
    if not text:
        return False
    if len(text.split()) >= _GATE_MAX_WORDS:
        return False
    from scraper.cleaner import looks_like_locked  # lazy: A2 module

    if looks_like_locked(text):
        return True
    lowered = text.lower()
    return any(marker in lowered for marker in _GATE_MARKERS)


class WebNovelAdapter(SiteAdapter):
    """Adapter for webnovel.com (JS-rendered TOC, paywalled chapters)."""

    name: ClassVar[str] = "webnovel"
    sites: ClassVar[tuple[str, ...]] = _SITES

    def detect(self, url: str) -> bool:
        return _matches_site(url)

    async def fetch_toc(self, url: str) -> list[ChapterPreview]:
        entries: list[ChapterPreview] = []
        try:
            html = await http.fetch_html(url)
            entries = parse_toc_html(html, url)
        except ScrapeError as exc:
            # Cloudflare/403 on the plain fetch: the headed persistent-profile
            # browser is the frozen remediation path — try it before failing.
            if exc.code not in (ScrapeErrorCode.CLOUDFLARE_BLOCK, ScrapeErrorCode.HTTP_403):
                raise
        if len(entries) >= _BROWSER_FALLBACK_MIN_LINKS:
            return entries

        # JS shell (or Cloudflare block): render with the real browser.
        from scraper import browser  # lazy: must never require Playwright at import

        rendered = await browser.get_browser_session().render_html(url)
        rendered_entries = parse_toc_html(rendered, url)
        if rendered_entries:
            return rendered_entries
        if entries:
            return entries
        raise ScrapeError(
            ScrapeErrorCode.PARSE_ERROR,
            "no chapter links found on WebNovel TOC page",
            url=url,
        )

    async def fetch_chapter(self, url: str) -> ChapterContent:
        html = await http.fetch_html(url)
        soup = make_soup(html)
        title = _page_title(soup)

        first_text: Optional[str] = None
        chosen: Optional[str] = None
        for selector in _CONTENT_SELECTORS:
            node = soup.select_one(selector)
            if node is None:
                continue
            text = node.get_text(separator="\n")
            if text.strip() and first_text is None:
                # remember even a too-short extraction: it carries the gate
                # text needed for the paywall check below
                first_text = text
            if len(text.strip()) >= MIN_CONTENT_CHARS:
                chosen = text
                break

        if chosen is not None:
            return ChapterContent(
                url=url,
                title=title,
                raw_html=html,
                cleaned_text=_clean_text(chosen),
            )

        probe = first_text if first_text is not None else soup.get_text(" ", strip=True)
        if _looks_paywalled(probe):
            raise ScrapeError(
                ScrapeErrorCode.EMPTY_CONTENT,
                "locked/paywalled chapter has no extractable text",
                url=url,
            )
        return await _generic_chapter(url)

    async def fetch_metadata(self, url: str) -> Optional[NovelMeta]:
        """Best-effort novel title; any fetch/parse failure yields None."""
        try:
            html = await http.fetch_html(url)
            return NovelMeta(title=guess_novel_title(html))
        except ScrapeError:
            return None
