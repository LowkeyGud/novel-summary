"""FreeWebNovel adapter tests — both discovery methods, no live network.

All fetches go through a monkeypatched ``scraper.http.fetch_html`` (patched
via the module object, which is how the adapter calls it) serving fixture
HTML. Fixtures mirror the real site: ``#indexListPage`` data attributes, a
repeating "latest releases" block, a "Read first" pin, and 40-chapter page
chunks listed newest-first.
"""

from __future__ import annotations

import pytest

from scraper.adapters import FreeWebNovelAdapter
from scraper.errors import ScrapeError
from scraper.registry import ADAPTER_CLASSES, resolve

NOVEL_URL = "https://freewebnovel.com/novel/beyond-the-timescape"
CHAPTER_URL = NOVEL_URL + "/chapter-1"


def chapter_link(n: int, title: str) -> str:
    return (
        f'<li><span class="glyphicon glyphicon-book right-5"></span>'
        f'<a href="{NOVEL_URL}/chapter-{n}" title="{title}" class="con">{title}</a></li>'
    )


def novel_page(pages: int, total_chapters: int, body: str) -> str:
    return f"""<html><head><title>Beyond the Timescape | Free Web Novel</title></head><body>
    <div class="main" id="indexListPage"
         data-article-id="3403" data-current-page="1"
         data-page-size="40" data-total-page="{pages}"
         data-total-chapters="{total_chapters}">
      <div class="wp">{body}</div>
    </div>
    </body></html>"""


def install_page_fetch(monkeypatch, page_html) -> None:
    """Serve ``?page=N`` fixtures from ``page_html: dict[int, str]``."""

    async def fake_fetch_html(url, *, timeout=20.0, client=None, limiter=None):
        page = 1
        if "page=" in url:
            page = int(url.split("page=")[-1])
        if page not in page_html:
            from scraper.errors import ScrapeError, ScrapeErrorCode

            raise ScrapeError(ScrapeErrorCode.HTTP_404, f"HTTP 404 ({url})", url=url)
        return page_html[page]

    monkeypatch.setattr("scraper.http.fetch_html", fake_fetch_html)


def test_can_handle_and_registry_order():
    adapter = resolve(NOVEL_URL)
    assert isinstance(adapter, FreeWebNovelAdapter)
    assert resolve(CHAPTER_URL).name == "freewebnovel"
    assert resolve("https://example.com/x") is not FreeWebNovelAdapter  # generic catch-all
    assert FreeWebNovelAdapter in ADAPTER_CLASSES


async def test_toc_paginates_sorts_and_dedupes(monkeypatch):
    """Method B — TOC pages: pin collapses into the titled entry, ascending.

    Page 1: pin "Read first" → chapter-1, latest block (1447), chapters
    1-2 (titled). Page 2: latest block again (dedupe) + chapters 3-4.
    """
    page1 = novel_page(
        pages=2,
        total_chapters=4,
        body=(
            f'<a href="{NOVEL_URL}/chapter-1" class="con">Read first</a>'
            + chapter_link(1447, "Chapter 1354: Beyond the Timescape")
            + chapter_link(1, "Chapter 1: Living")
            + chapter_link(2, "Chapter 2: Mutagen")
        ),
    )
    page2 = novel_page(
        pages=2,
        total_chapters=4,
        body=(
            chapter_link(1447, "Chapter 1354: Beyond the Timescape")
            + chapter_link(3, "Chapter 3: Bronze Dragon Chariot")
            + chapter_link(4, "Chapter 4: White-Robed Elder")
        ),
    )
    install_page_fetch(monkeypatch, {1: page1, 2: page2})

    toc = await FreeWebNovelAdapter().fetch_toc(NOVEL_URL)
    # The fixture's truncated pagination yields 5 entries sorted by chapter
    # number: 1-4 from the page chunks, then the latest-release 1447. (With
    # the real full pagination 1..1447 is contiguous, so positions equal
    # numbers — that completeness is exactly what fetching every page buys.)
    assert [e.chapter_index for e in toc] == [1, 2, 3, 4, 5]
    assert [e.url.rsplit("/", 1)[-1] for e in toc] == [
        "chapter-1",
        "chapter-2",
        "chapter-3",
        "chapter-4",
        "chapter-1447",
    ]
    # the pin's title lost to the real listing title
    assert toc[0].title == "Chapter 1: Living"
    assert toc[1].title == "Chapter 2: Mutagen"
    assert toc[4].title == "Chapter 1354: Beyond the Timescape"


async def test_toc_accepts_chapter_url(monkeypatch):
    """A chapter URL folds back to the novel page for TOC discovery."""
    page1 = novel_page(pages=1, total_chapters=1, body=chapter_link(1, "Chapter 1: Living"))
    calls: list[str] = []

    async def fake_fetch_html(url, *, timeout=20.0, client=None, limiter=None):
        calls.append(url)
        return page1

    monkeypatch.setattr("scraper.http.fetch_html", fake_fetch_html)
    toc = await FreeWebNovelAdapter().fetch_toc(CHAPTER_URL)
    assert [e.url for e in toc] == [NOVEL_URL + "/chapter-1"]
    assert calls and calls[0] == NOVEL_URL  # chapter URL folded to the novel page


async def test_toc_increment_fallback(monkeypatch):
    """Method A — when no TOC page lists chapters, probe /chapter-N ascending.

    The novel page has no chapter links; chapter-1/2 fetch fine, then three
    consecutive 404s stop the probe. Titles come from the page <title>.
    """
    empty = "<html><head><title>Beyond the Timescape | Free Web Novel</title></head><body>no list</body></html>"

    def chapter_page(n: int) -> str:
        return (
            f"<html><head><title>Beyond the Timescape - Chapter {n}: Title {n}"
            f" - Free Web Novel</title></head><body>story {n}</body></html>"
        )

    async def fake_fetch_html(url, *, timeout=20.0, client=None, limiter=None):
        if "/chapter-" in url:
            n = int(url.rsplit("-", 1)[-1])
            if n <= 2:
                return chapter_page(n)
        from scraper.errors import ScrapeError, ScrapeErrorCode

        raise ScrapeError(ScrapeErrorCode.HTTP_404, "HTTP 404", url=url)

    monkeypatch.setattr("scraper.http.fetch_html", fake_fetch_html)
    adapter = FreeWebNovelAdapter()
    toc = await adapter.fetch_toc(f"{NOVEL_URL}-js-shell")
    assert [e.chapter_index for e in toc] == [1, 2]
    assert toc[0].title == "Chapter 1: Title 1"
    assert toc[1].url.endswith("/chapter-2")


async def test_toc_increment_makes_no_progress_then_raises(monkeypatch):
    """Nothing on the TOC page and chapter-1 404s → PARSE_ERROR, no hang."""
    from scraper.errors import ScrapeError, ScrapeErrorCode

    async def fake_fetch_html(url, *, timeout=20.0, client=None, limiter=None):
        raise ScrapeError(ScrapeErrorCode.HTTP_404, "HTTP 404", url=url)

    monkeypatch.setattr("scraper.http.fetch_html", fake_fetch_html)
    with pytest.raises(ScrapeError) as excinfo:
        await FreeWebNovelAdapter().fetch_toc(NOVEL_URL)
    assert excinfo.value.code == ScrapeErrorCode.PARSE_ERROR
