"""Tests for the TOC/adapter layer: scraper.toc, scraper.registry, adapters.

No live network anywhere: every adapter fetch goes through a monkeypatched
``scraper.http.fetch_html`` (patched via the module object, which is how the
adapters call it) returning fixture HTML, and the Playwright browser path is
stubbed by monkeypatching ``scraper.browser.get_browser_session``.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from scraper.adapters import NovelBinAdapter, RoyalRoadAdapter, WebNovelAdapter
from scraper.base import ChapterContent
from scraper.errors import ScrapeError, ScrapeErrorCode
from scraper.registry import ADAPTER_CLASSES, GenericAdapter, all_adapter_names, resolve
from scraper.toc import guess_novel_title, parse_toc_html

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load(*parts: str) -> str:
    return (FIXTURES.joinpath(*parts)).read_text(encoding="utf-8")


def install_fake_fetch(monkeypatch, html=None, *, exc=None, calls=None) -> None:
    """Replace scraper.http.fetch_html with a fixture-returning fake.

    ``calls`` (a list) records every requested URL; ``exc`` is raised instead
    of returning ``html`` when given.
    """

    async def fake_fetch_html(url, *, timeout=20.0, client=None, limiter=None):
        if calls is not None:
            calls.append(url)
        if exc is not None:
            raise exc
        assert html is not None
        return html

    monkeypatch.setattr("scraper.http.fetch_html", fake_fetch_html)


class StubBrowserSession:
    """Minimal stand-in for scraper.browser.BrowserSession (nothing launches)."""

    def __init__(self, html: str) -> None:
        self.html = html
        self.rendered: list[str] = []

    async def render_html(self, url, *, wait_until="networkidle", timeout_ms=30000):
        self.rendered.append(url)
        return self.html


RR_BASE = "https://www.royalroad.com/fiction/26275/old-gods-new-world-old/"
RR_TOC_URL = RR_BASE
RR_CHAPTER_URL = (
    "https://www.royalroad.com/fiction/26275/old-gods-new-world-old/chapter/443252/important-an"
)
RR_EXPECTED_URLS = [
    "https://www.royalroad.com/fiction/26275/old-gods-new-world-old/chapter/443252/important-an",
    "https://www.royalroad.com/fiction/26275/old-gods-new-world-old/chapter/518716/update",
    "https://www.royalroad.com/fiction/26275/old-gods-new-world-old/chapter/992448/update-2",
    "https://www.royalroad.com/fiction/26275/old-gods-new-world-old/chapter/1000001/first-steps",
]
RR_EXPECTED_TITLES = ["Important AN", "Update", "Update 2", "First Steps"]

NB_BASE = "https://novelbin.com/shadow-slave/"
NB_EXPECTED_URLS = [
    "https://novelbin.com/shadow-slave/chapter-1",
    "https://novelbin.com/shadow-slave/chapter-2",
    "https://novelbin.com/shadow-slave/chapter-10",
]

WN_BASE = "https://www.webnovel.com/book/26377957405048605/Shadow-Slave"
WN_CHAPTER_IDS = [
    "14295834930458901",
    "14296123745069805",
    "14296479008287405",
    "14296789276147805",
    "14297098134929005",
    "14297410893214705",
]
WN_EXPECTED_URLS = [f"{WN_BASE}/{cid}" for cid in WN_CHAPTER_IDS]


# ---------------------------------------------------------------------------
# parse_toc_html
# ---------------------------------------------------------------------------


async def test_parse_toc_ordered_list_relative_urls_and_indices():
    html = """
    <html><body>
      <ol>
        <li><a href="/novel/great-march/chapter-1">The Great March</a></li>
        <li><a href="chapter-2">Two Rivers</a></li>
        <li><a href="https://example.com/novel/great-march/chapter-3">The Ford</a></li>
      </ol>
    </body></html>
    """
    entries = parse_toc_html(html, "https://example.com/novel/great-march/")
    assert [e.url for e in entries] == [
        "https://example.com/novel/great-march/chapter-1",
        "https://example.com/novel/great-march/chapter-2",
        "https://example.com/novel/great-march/chapter-3",
    ]
    assert [e.chapter_index for e in entries] == [1, 2, 3]
    assert [e.title for e in entries] == ["The Great March", "Two Rivers", "The Ford"]


def test_parse_toc_unordered_list_deduplicates():
    html = """
    <html><body>
      <ul class="chapter-list">
        <li><a href="/book/1/ch-1">One</a></li>
        <li><a href="/book/1/ch-1">One again</a></li>
        <li><a href="/book/1/ch-2">Two</a></li>
      </ul>
    </body></html>
    """
    entries = parse_toc_html(html, "https://site.example/book/1/")
    assert len(entries) == 2  # duplicate URL dropped, first title kept
    assert [e.url for e in entries] == ["https://site.example/book/1/ch-1", "https://site.example/book/1/ch-2"]
    assert [e.title for e in entries] == ["One", "Two"]
    assert [e.chapter_index for e in entries] == [1, 2]


def test_parse_toc_table_container_royalroad_fixture():
    entries = parse_toc_html(load("toc", "royalroad_toc.html"), RR_TOC_URL)
    assert [e.url for e in entries] == RR_EXPECTED_URLS  # relative href resolved, dedupe applied
    assert [e.title for e in entries] == RR_EXPECTED_TITLES
    assert [e.chapter_index for e in entries] == [1, 2, 3, 4]
    assert all("/chapter/" in e.url for e in entries)


def test_parse_toc_div_container_novelbin_fixture():
    # the fixture also carries a <script> JSON blob with two more chapters;
    # the generic parser must see exactly the three anchors
    entries = parse_toc_html(load("toc", "novelbin_toc.html"), NB_BASE)
    assert [e.url for e in entries] == NB_EXPECTED_URLS
    assert [e.title for e in entries] == [
        "Chapter 1: Nightmare Begins",
        "Chapter 2: The Judge",
        "Chapter 10: Gloomy Day",
    ]
    assert [e.chapter_index for e in entries] == [1, 2, 3]


def test_parse_toc_document_fallback_drops_junk():
    html = """
    <html><body>
      <p><a href="javascript:void(0)">Theme</a></p>
      <p><a href="mailto:web@site.example">Mail</a></p>
      <p><a href="#top">Top</a></p>
      <p><a href="/">Home</a></p>
      <p><a href="/my-novel/toc">Back to TOC</a></p>
      <p><a href="/my-novel/chapters">All chapters index</a></p>
      <p><a href="/page/2">Next page</a></p>
      <p><a href="/my-novel/chapter-1">First</a></p>
      <p><a href="/my-novel/chapter-2">Second</a></p>
      <p><a href="/my-novel/chapter-1">First (dup)</a></p>
      <p><a href="/my-novel/book/987654">Id page</a></p>
    </body></html>
    """
    # no ol/ul/table or hinted containers -> whole-document fallback
    entries = parse_toc_html(html, "https://site.example/my-novel/toc")
    assert [e.url for e in entries] == [
        "https://site.example/my-novel/chapter-1",
        "https://site.example/my-novel/chapter-2",
        "https://site.example/my-novel/book/987654",  # webnovel-style trailing id
    ]
    assert [e.title for e in entries] == ["First", "Second", "Id page"]
    assert [e.chapter_index for e in entries] == [1, 2, 3]


def test_parse_toc_no_matches_returns_empty():
    assert parse_toc_html("<html><body><p>Nothing chapter-like here</p></body></html>",
                          "https://site.example/x") == []
    assert parse_toc_html("", "https://site.example/x") == []


def test_parse_toc_titleless_anchor_gets_none():
    html = '<html><body><ul><li><a href="/n/chapter-1"><img src="x.png"></a></li></ul></body></html>'
    entries = parse_toc_html(html, "https://site.example/n/")
    assert len(entries) == 1
    assert entries[0].title is None


# ---------------------------------------------------------------------------
# guess_novel_title
# ---------------------------------------------------------------------------


def test_guess_novel_title_prefers_og_title_and_strips_suffix():
    html = load("toc", "royalroad_toc.html")
    assert guess_novel_title(html) == "Old Gods, New World"


def test_guess_novel_title_fallback_chain():
    h1_only = "<html><body><h1>  The   Forge Priest </h1><p>x</p></body></html>"
    assert guess_novel_title(h1_only) == "The Forge Priest"
    title_only = "<html><head><title>Awesome Novel – Read Online</title></head><body></body></html>"
    assert guess_novel_title(title_only) == "Awesome Novel"
    assert guess_novel_title("<html><body><p>no metadata</p></body></html>") is None
    assert guess_novel_title("") is None


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------


def test_registry_resolve_matches_sites():
    assert isinstance(resolve("https://www.royalroad.com/fiction/26275/x"), RoyalRoadAdapter)
    assert isinstance(resolve("https://royalroad.com/fiction/1/y"), RoyalRoadAdapter)
    assert isinstance(resolve("https://blog.royalroad.com/whatever"), RoyalRoadAdapter)
    assert isinstance(resolve("https://novelbin.net/shadow-slave"), NovelBinAdapter)
    assert isinstance(resolve("https://www.webnovel.com/book/123/Name"), WebNovelAdapter)
    assert isinstance(resolve("https://example.com/novel/unknown"), GenericAdapter)
    assert isinstance(resolve("not-a-url"), GenericAdapter)


def test_registry_adapter_classes_and_names():
    assert [cls.name for cls in ADAPTER_CLASSES] == [
        "royalroad",
        "novelbin",
        "webnovel",
        "freewebnovel",
    ]
    assert all_adapter_names() == [
        "royalroad",
        "novelbin",
        "webnovel",
        "freewebnovel",
        "generic",
    ]


# ---------------------------------------------------------------------------
# RoyalRoadAdapter
# ---------------------------------------------------------------------------


async def test_royalroad_fetch_toc(monkeypatch):
    calls: list[str] = []
    install_fake_fetch(monkeypatch, load("toc", "royalroad_toc.html"), calls=calls)
    entries = await RoyalRoadAdapter().fetch_toc(RR_TOC_URL)
    assert calls == [RR_TOC_URL]
    assert [e.url for e in entries] == RR_EXPECTED_URLS
    assert [e.title for e in entries] == RR_EXPECTED_TITLES
    assert [e.chapter_index for e in entries] == [1, 2, 3, 4]


async def test_royalroad_fetch_toc_whole_page_fallback_and_host_filter(monkeypatch):
    # no #chapters container: the adapter falls back to any /chapter/ link on
    # the page, dropping off-site "mirror" chapter links
    html = """
    <html><body>
      <div class="layout">
        <a href="https://other-site.example/novel/x/chapter/9/mirror">Mirror</a>
        <a href="/fiction/26275/old-gods-new-world-old/chapter/7/hello">Hello</a>
      </div>
    </body></html>
    """
    install_fake_fetch(monkeypatch, html)
    entries = await RoyalRoadAdapter().fetch_toc(RR_TOC_URL)
    assert len(entries) == 1
    assert entries[0].url == (
        "https://www.royalroad.com/fiction/26275/old-gods-new-world-old/chapter/7/hello"
    )
    assert entries[0].title == "Hello"


async def test_royalroad_fetch_chapter(monkeypatch):
    fixture = load("adapters", "royalroad", "chapter.html")
    install_fake_fetch(monkeypatch, fixture)
    content = await RoyalRoadAdapter().fetch_chapter(RR_CHAPTER_URL)
    assert isinstance(content, ChapterContent)
    assert content.raw_html == fixture  # raw HTML preserved untouched
    assert content.title == "Chapter 1: The Coma"
    assert "silence had teeth" in content.cleaned_text
    assert "counting the steps to the door" in content.cleaned_text
    # nav junk and the author note live outside .chapter-content
    assert "Previous Chapter" not in content.cleaned_text
    assert "Author's Note" not in content.cleaned_text
    assert "Privacy Policy" not in content.cleaned_text


async def test_royalroad_fetch_metadata(monkeypatch):
    install_fake_fetch(monkeypatch, load("toc", "royalroad_toc.html"))
    meta = await RoyalRoadAdapter().fetch_metadata(RR_TOC_URL)
    assert meta is not None
    assert meta.title == "Old Gods, New World"


async def test_adapter_falls_back_to_generic_extractor(monkeypatch):
    """When no site-specific selector matches, adapters defer to A2's
    scraper.generic.fetch_chapter_generic (stubbed here via sys.modules)."""
    calls: list[str] = []
    install_fake_fetch(monkeypatch, "<html><body><p>minimal page</p></body></html>", calls=calls)

    stub = types.ModuleType("scraper.generic")
    seen_urls: list[str] = []

    async def fake_generic(url, *, client=None):
        seen_urls.append(url)
        return ChapterContent(url=url, title="Generic Title", raw_html="RAW", cleaned_text="generic extracted body text")

    stub.fetch_chapter_generic = fake_generic  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "scraper.generic", stub)

    chapter_url = "https://www.royalroad.com/fiction/1/x/chapter/2/y"
    content = await RoyalRoadAdapter().fetch_chapter(chapter_url)
    assert content.cleaned_text == "generic extracted body text"
    assert content.title == "Generic Title"
    assert seen_urls == [chapter_url]


# ---------------------------------------------------------------------------
# NovelBinAdapter
# ---------------------------------------------------------------------------


async def test_novelbin_fetch_toc(monkeypatch):
    install_fake_fetch(monkeypatch, load("toc", "novelbin_toc.html"))
    entries = await NovelBinAdapter().fetch_toc(NB_BASE)
    assert [e.url for e in entries] == NB_EXPECTED_URLS
    assert [e.chapter_index for e in entries] == [1, 2, 3]
    assert entries[0].title == "Chapter 1: Nightmare Begins"


async def test_novelbin_toc_json_blob_fallback(monkeypatch):
    # no anchors at all (client-rendered list); blob chapters arrive
    # out of order and must be re-sorted by their chapter number
    html = """
    <html><body>
      <div class="wrap">Loading chapters...</div>
      <script>window.__CHAPTERS__=[
        {"url":"/shadow-slave/chapter-3","name":"Chapter 3"},
        {"url":"https://novelbin.com/shadow-slave/chapter-1","name":"Chapter 1"},
        {"url":"/shadow-slave/chapter-10","name":"Chapter 10"},
        {"url":"/shadow-slave/chapter-2","name":"Chapter 2"}
      ];</script>
    </body></html>
    """
    install_fake_fetch(monkeypatch, html)
    entries = await NovelBinAdapter().fetch_toc(NB_BASE)
    assert [e.url for e in entries] == [
        "https://novelbin.com/shadow-slave/chapter-1",
        "https://novelbin.com/shadow-slave/chapter-2",
        "https://novelbin.com/shadow-slave/chapter-3",
        "https://novelbin.com/shadow-slave/chapter-10",
    ]
    assert [e.chapter_index for e in entries] == [1, 2, 3, 4]
    assert all(e.title is None for e in entries)


async def test_novelbin_fetch_chapter(monkeypatch):
    fixture = load("adapters", "novelbin", "chapter.html")
    install_fake_fetch(monkeypatch, fixture)
    content = await NovelBinAdapter().fetch_chapter("https://novelbin.com/shadow-slave/chapter-1")
    assert content.raw_html == fixture
    assert content.title == "Chapter 1: Nightmare Begins"
    assert "Sunny dreamed of the ruined city" in content.cleaned_text
    assert "the first sign the world had changed" in content.cleaned_text
    # nav/footer/ads live outside #chr-content
    assert "Privacy Policy" not in content.cleaned_text
    assert "Advertisement" not in content.cleaned_text
    assert "Latest Release" not in content.cleaned_text


# ---------------------------------------------------------------------------
# WebNovelAdapter
# ---------------------------------------------------------------------------


async def test_webnovel_fetch_toc_httpx_path_when_links_present(monkeypatch):
    # 6 chapter-like links in the httpx HTML: no browser needed
    class ExplodingSession:
        async def render_html(self, url, **kwargs):  # pragma: no cover
            raise AssertionError("browser must not be used when httpx HTML suffices")

    install_fake_fetch(monkeypatch, load("toc", "webnovel_toc_rendered.html"))
    monkeypatch.setattr("scraper.browser.get_browser_session", lambda: ExplodingSession())
    entries = await WebNovelAdapter().fetch_toc(WN_BASE)
    assert [e.url for e in entries] == WN_EXPECTED_URLS
    assert [e.chapter_index for e in entries] == [1, 2, 3, 4, 5, 6]
    assert entries[0].title == "Chapter 1: Nightmare Begins"


async def test_webnovel_fetch_toc_js_shell_falls_back_to_browser(monkeypatch):
    # the JS shell carries only one chapter-like link (< 5) -> browser render
    stub = StubBrowserSession(load("toc", "webnovel_toc_rendered.html"))
    install_fake_fetch(monkeypatch, load("toc", "webnovel_toc_js.html"))
    monkeypatch.setattr("scraper.browser.get_browser_session", lambda: stub)
    entries = await WebNovelAdapter().fetch_toc(WN_BASE)
    assert stub.rendered == [WN_BASE]
    assert [e.url for e in entries] == WN_EXPECTED_URLS
    assert [e.chapter_index for e in entries] == [1, 2, 3, 4, 5, 6]


async def test_webnovel_fetch_toc_cloudflare_block_falls_back_to_browser(monkeypatch):
    stub = StubBrowserSession(load("toc", "webnovel_toc_rendered.html"))
    install_fake_fetch(
        monkeypatch,
        exc=ScrapeError(ScrapeErrorCode.CLOUDFLARE_BLOCK, "Cloudflare challenge detected", url=WN_BASE),
    )
    monkeypatch.setattr("scraper.browser.get_browser_session", lambda: stub)
    entries = await WebNovelAdapter().fetch_toc(WN_BASE)
    assert stub.rendered == [WN_BASE]
    assert len(entries) == 6


async def test_webnovel_fetch_chapter(monkeypatch):
    fixture = load("adapters", "webnovel", "chapter.html")
    install_fake_fetch(monkeypatch, fixture)
    content = await WebNovelAdapter().fetch_chapter(f"{WN_BASE}/14295834930458901")
    assert content.raw_html == fixture
    assert content.title == "Chapter 1: Nightmare Begins"
    assert "the wards counted him" in content.cleaned_text
    assert "it stood ajar" in content.cleaned_text
    # page chrome lives outside .cha-words
    assert "Latest Release" not in content.cleaned_text
    assert "WebNovel" not in content.cleaned_text


async def test_webnovel_locked_chapter_raises_empty_content(monkeypatch):
    install_fake_fetch(monkeypatch, load("adapters", "webnovel", "chapter_locked.html"))
    with pytest.raises(ScrapeError) as excinfo:
        await WebNovelAdapter().fetch_chapter(f"{WN_BASE}/14297410893214705")
    assert excinfo.value.code is ScrapeErrorCode.EMPTY_CONTENT
    assert excinfo.value.url == f"{WN_BASE}/14297410893214705"


# ---------------------------------------------------------------------------
# GenericAdapter
# ---------------------------------------------------------------------------


async def test_generic_adapter_toc_parse_error_on_linkless_page(monkeypatch):
    install_fake_fetch(monkeypatch, "<html><body><p>No links at all</p></body></html>")
    url = "https://unknown-site.example/novel/x/toc"
    with pytest.raises(ScrapeError) as excinfo:
        await GenericAdapter().fetch_toc(url)
    assert excinfo.value.code is ScrapeErrorCode.PARSE_ERROR
    assert excinfo.value.url == url


async def test_generic_adapter_metadata(monkeypatch):
    html = (
        "<html><head><meta property='og:title' content='The Iron Teeth | A Web Serial'>"
        "</head><body></body></html>"
    )
    install_fake_fetch(monkeypatch, html)
    meta = await GenericAdapter().fetch_metadata("https://example.com/novel/iron-teeth")
    assert meta is not None
    assert meta.title == "The Iron Teeth"

    # fetch/parse failures are swallowed: metadata stays best-effort
    async def boom(url, **kwargs):
        raise ScrapeError(ScrapeErrorCode.HTTP_404, "HTTP 404", url=url)

    monkeypatch.setattr("scraper.http.fetch_html", boom)
    assert await GenericAdapter().fetch_metadata("https://example.com/novel/iron-teeth") is None
