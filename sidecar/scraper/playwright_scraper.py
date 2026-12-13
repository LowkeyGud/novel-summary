"""JS-rendered chapter extraction — the Playwright fallback path.

Browser policy (frozen, mirrors ``scraper.browser``):

* The automation browser is the **system Edge/Chrome running HEADED** with a
  **persistent user profile** (``data_dir()/scraper-profile``). This is a
  desktop app interacting with free novel sites: headless browsers trip
  Cloudflare/bot checks immediately, and a persistent, warm profile makes the
  session look like a returning visitor whose cookies survive sidecar
  restarts.
* The ONLY headless path is the explicit ``NOVEL_SUMMARY_SCRAPER_HEADLESS=1``
  debug flag (or ``headless=True`` on the ``BrowserSession`` constructor) —
  never used by production code.
* Playwright is never imported at module import time here; ``render_html``
  (via the injected/shared ``BrowserSession``) owns the lazy import. Tests
  inject a fake session — no browser is ever launched in the test suite.

Error mapping for ``render_html`` failures:

* ``ScrapeError`` → propagates unchanged (never re-wrapped);
* playwright ``TimeoutError`` / built-in ``TimeoutError`` (== ``asyncio.
  TimeoutError`` on Python 3.11+) → ``ScrapeError(TIMEOUT)``;
* anything else → ``ScrapeError(UNKNOWN)``.

The rendered HTML then goes through the SAME extraction pipeline as
``scraper.generic`` (extract_text → clean_text → EMPTY_CONTENT guard), so
both paths return identically shaped ``ChapterContent`` objects.
"""

from __future__ import annotations

import asyncio
from typing import Optional

from scraper import generic
from scraper.base import ChapterContent
from scraper.browser import BrowserSession, get_browser_session
from scraper.cleaner import clean_text
from scraper.errors import ScrapeError, ScrapeErrorCode

__all__ = ["render_and_extract", "fetch_chapter_playwright"]


def _is_playwright_timeout(exc: BaseException) -> bool:
    """True if ``exc`` is playwright's TimeoutError (lazy import: playwright
    must never be required just to import this module)."""
    try:
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError
    except Exception:  # pragma: no cover - playwright absent/misinstalled
        return False
    return isinstance(exc, PlaywrightTimeoutError)


async def render_and_extract(
    url: str,
    *,
    session: Optional[BrowserSession] = None,
) -> ChapterContent:
    """Render ``url`` in the headed browser, then run the generic extraction
    pipeline on the rendered DOM."""
    browser = session if session is not None else get_browser_session()
    try:
        html = await browser.render_html(url)
    except ScrapeError:
        raise
    except (asyncio.TimeoutError, TimeoutError):
        raise ScrapeError(
            ScrapeErrorCode.TIMEOUT, f"browser render timed out: {url}", url=url
        ) from None
    except Exception as exc:
        if _is_playwright_timeout(exc):
            raise ScrapeError(
                ScrapeErrorCode.TIMEOUT, f"browser render timed out: {url}", url=url
            ) from exc
        raise ScrapeError(
            ScrapeErrorCode.UNKNOWN, f"browser render failed: {exc}", url=url
        ) from exc

    text = await generic.extract_text(html)
    cleaned = generic._promote_paragraphs(clean_text(text))
    if len(cleaned.strip()) < generic.MIN_CLEAN_CHARS:
        raise ScrapeError(
            ScrapeErrorCode.EMPTY_CONTENT,
            f"extracted text too short (<{generic.MIN_CLEAN_CHARS} chars)",
            url=url,
        )
    title = generic.extract_title(html)
    return ChapterContent(url=url, title=title, raw_html=html, cleaned_text=cleaned)


# Interface parity with scraper.generic.fetch_chapter_generic.
fetch_chapter_playwright = render_and_extract
