"""Generic chapter extraction via trafilatura with readability-lxml fallback.

Pipeline for one chapter URL:

1. Fetch raw HTML through ``scraper.http.fetch_html`` (rate-limited, retryable,
   classified errors). Called via the module object so tests can monkeypatch
   ``scraper.http.fetch_html``.
2. ``extract_text``:
   * First try ``trafilatura.extract(..., output_format="html",
     include_formatting=True, include_comments=False, include_tables=False)``
     inside ``asyncio.to_thread``, then pass the extracted HTML through
     ``scraper.cleaner.html_to_lightweight_markup`` so paragraphs, scene
     breaks, and ``*italic*`` / ``**bold**`` formatting are preserved.
   * If trafilatura returns empty or yields fewer than ``MIN_CLEAN_CHARS``,
     fall back to ``readability.Document(html).summary()`` ->
     ``html_to_lightweight_markup``.
3. ``scraper.cleaner.clean_text`` — nav/ad/watermark/author-note stripping.
4. **EMPTY_CONTENT guard**: if cleaned text < ``MIN_CLEAN_CHARS`` (40), raise
   ``ScrapeError(EMPTY_CONTENT)``.
5. ``extract_title`` — best-effort metadata title (``None`` on failure).
6. Return ``ChapterContent(url, title, raw_html, cleaned_text)``.
"""

from __future__ import annotations

import asyncio
import re
from typing import Optional

import trafilatura

from scraper import http
from scraper.base import ChapterContent
from scraper.cleaner import clean_text, html_to_lightweight_markup
from scraper.errors import ScrapeError, ScrapeErrorCode

# Below this many cleaned characters a page is treated as "no chapter here".
MIN_CLEAN_CHARS = 40

__all__ = [
    "MIN_CLEAN_CHARS",
    "extract_text",
    "extract_title",
    "fetch_chapter_generic",
]


def _readability_extract_html(html: str) -> str:
    """Synchronous readability-lxml fallback returning main article HTML."""
    try:
        from readability import Document  # lazy/optional fallback

        doc = Document(html)
        return doc.summary(html_partial=True) or ""
    except Exception:
        return ""


def _extract_sync(html: str) -> str:
    """Try trafilatura (HTML with formatting), falling back to readability-lxml."""
    if not html or not html.strip():
        return ""

    extracted_html = trafilatura.extract(
        html,
        output_format="html",
        include_formatting=True,
        include_comments=False,
        include_tables=False,
    )
    if extracted_html:
        text = html_to_lightweight_markup(extracted_html)
        if len(text.strip()) >= MIN_CLEAN_CHARS:
            return text
    else:
        text = ""

    # Fallback: readability-lxml for pages trafilatura skips or over-prunes.
    readability_html = _readability_extract_html(html)
    if readability_html:
        fallback_text = html_to_lightweight_markup(readability_html)
        if len(fallback_text.strip()) > len(text.strip()):
            return fallback_text
    return text


async def extract_text(html: str) -> str:
    """Main-text extraction off the event loop. ``""`` when nothing usable."""
    return await asyncio.to_thread(_extract_sync, html)


def extract_title(html: str) -> Optional[str]:
    """Best-effort chapter title from trafilatura metadata (never raises)."""
    try:
        meta = trafilatura.bare_extraction(html, with_metadata=True)
    except Exception:
        return None
    if meta is None:
        return None
    if isinstance(meta, dict):
        title = meta.get("title")
    else:
        title = getattr(meta, "title", None)
    if isinstance(title, str) and title.strip():
        return title.strip()
    return None


def _promote_paragraphs(text: str) -> str:
    """Promote single newlines to blank-line paragraph breaks if absent."""
    if "\n\n" in text:
        return text
    return re.sub(r"(?<!\n)\n(?!\n)", "\n\n", text)


async def fetch_chapter_generic(url: str, *, client=None) -> ChapterContent:
    """Fetch + extract one chapter page generically.

    Raises ``ScrapeError`` — whatever ``http.fetch_html`` classified, or
    ``EMPTY_CONTENT`` when the cleaned text is under ``MIN_CLEAN_CHARS``.
    """
    html = await http.fetch_html(url, client=client)
    text = await extract_text(html)
    cleaned = _promote_paragraphs(clean_text(text))
    if len(cleaned.strip()) < MIN_CLEAN_CHARS:
        raise ScrapeError(
            ScrapeErrorCode.EMPTY_CONTENT,
            f"extracted text too short (<{MIN_CLEAN_CHARS} chars)",
            url=url,
        )
    title = extract_title(html)
    return ChapterContent(url=url, title=title, raw_html=html, cleaned_text=cleaned)
