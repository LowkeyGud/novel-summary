"""Tests for the chapter-content extraction layer (Phase 1-A, agent A2).

Covers ``scraper.cleaner``, ``scraper.generic`` and
``scraper.playwright_scraper``.

Rules honoured here: NO network (``scraper.http.fetch_html`` is monkeypatched
to return fixture HTML) and NO browser launch (``render_html`` comes from an
injected fake session, or ``scraper.playwright_scraper.get_browser_session``
is monkeypatched). Playwright's own ``TimeoutError`` class is only imported
for a test assertion — importing it never launches anything.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

import pytest

from scraper import generic, http
from scraper.base import ChapterContent
from scraper.cleaner import clean_text, looks_like_locked
from scraper.errors import ScrapeError, ScrapeErrorCode
from scraper.playwright_scraper import fetch_chapter_playwright, render_and_extract

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chapters"


def fixture(name: str) -> str:
    """Load one chapter HTML fixture (UTF-8)."""
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def _static_fetch(html: str):
    """Build a monkeypatch replacement for ``scraper.http.fetch_html``."""

    async def fake_fetch(url: str, **kwargs):
        return html

    return fake_fetch


# ---------------------------------------------------------------------------
# clean_text: navigation lines
# ---------------------------------------------------------------------------


class TestCleanTextNav:
    def test_nav_lines_dropped_and_story_kept(self):
        text = (
            "Kira ran toward the ridge.\n"
            "Previous Chapter\n"
            "Next Chapter\n"
            "Table of Contents\n"
            "Back to Contents\n"
            "Chapter Select\n"
            "Chapter List\n"
            "Index\n"
            "Previous\n"
            "Next\n"
            "She stopped at the edge."
        )
        out = clean_text(text)
        assert out == "Kira ran toward the ridge.\nShe stopped at the edge."

    def test_decorated_nav_lines_dropped(self):
        out = clean_text("« Previous Chapter »\n[ Index ]\n>> Next Chapter <<\nReal story line.")
        assert out == "Real story line."

    def test_nav_phrase_inside_sentence_is_kept(self):
        line = "She checked the chapter list twice before closing her notebook."
        assert clean_text(line) == line

    def test_chapter_title_line_and_short_dialogue_kept(self):
        text = 'Chapter 12: The Waking Fire\n"You\'re awake," said Dorn.\nKira ran.'
        assert clean_text(text) == text


# ---------------------------------------------------------------------------
# clean_text: separators
# ---------------------------------------------------------------------------


class TestCleanTextSeparators:
    def test_separator_lines_dropped(self):
        text = (
            "First paragraph.\n"
            "------------------\n"
            "***\n"
            "* * *\n"
            "====\n"
            "~~~~\n"
            "___\n"
            "———————\n"
            "Second paragraph."
        )
        assert clean_text(text) == "First paragraph.\nSecond paragraph."

    def test_single_dash_and_embedded_scene_text_kept(self):
        text = "He paused.\n—\n— scene —\nThen continued."
        assert clean_text(text) == text


# ---------------------------------------------------------------------------
# clean_text: ads / promos
# ---------------------------------------------------------------------------


class TestCleanTextAds:
    def test_ad_and_promo_lines_dropped(self):
        text = (
            "Story line one.\n"
            "Read more at https://novels.example/story\n"
            "Visit https://novels.example\n"
            "Join our Discord for the latest chapters!\n"
            "Support the translation on Patreon\n"
            "Ko-fi donations welcome\n"
            "Vote for us to unlock bonus chapters!\n"
            "Power stones, please!\n"
            "Advertisement\n"
            "Sponsored: totally unrelated shop\n"
            "Please rate this novel five stars\n"
            "Story line two."
        )
        assert clean_text(text) == "Story line one.\nStory line two."

    def test_long_line_containing_url_is_kept(self):
        line = (
            "The archive notice said that the full text lives at "
            "https://archive.example/novels/waking-fire/chapters and that "
            "readers should check back every morning for updates."
        )
        assert len(line.split()) >= 12  # above the URL-line word cutoff
        assert clean_text(line) == line


# ---------------------------------------------------------------------------
# clean_text: author notes + end-of-chapter tags
# ---------------------------------------------------------------------------


class TestCleanTextNotes:
    def test_trailing_author_note_block_dropped(self):
        text = (
            "Story line one.\n"
            "Story line two.\n"
            "Story line three.\n"
            "Story line four.\n"
            "Author's note: Sorry for the delay this week!\n"
            "Next chapter will be longer, I promise.\n"
            "Thanks for reading."
        )
        out = clean_text(text)
        assert out == "Story line one.\nStory line two.\nStory line three.\nStory line four."
        assert "Author's note" not in out
        assert "Next chapter will be longer" not in out

    @pytest.mark.parametrize(
        "marker",
        [
            "Translator's note: taken from the webnovel edition.",
            "Translator note: taken from the webnovel edition.",
            "Editor note: lightly edited for grammar.",
            "TL rant: I hate this arc.",
            "GN notes: chapter ends here.",
            "A/N: short chapter today.",
            "a/n – short chapter today.",
            "Note: written on a phone, forgive typos.",
            "Afterword: volume one is done.",
            "Author speaks: thank you for reading.",
            "Editor speaks: thank you for reading.",
        ],
    )
    def test_note_marker_variants_truncate_to_end(self, marker: str):
        text = "One.\nTwo.\nThree.\nFour.\n" + marker + "\npostscript line one.\npostscript line two."
        assert clean_text(text) == "One.\nTwo.\nThree.\nFour."

    def test_note_marker_with_too_few_story_lines_is_kept(self):
        # Marker at the top: zero story lines above → nothing may be dropped.
        text = (
            "Author's note: this story begins.\n"
            "Then the actual story continues for a while.\n"
            "And more story.\n"
            "And even more story."
        )
        assert clean_text(text) == text

    def test_note_marker_needs_three_story_lines_above(self):
        text = "One.\nTwo.\nAuthor's note: mid-text.\nFour.\nFive."
        assert clean_text(text) == text

    def test_last_note_marker_wins(self):
        text = (
            "One.\n"
            "Two.\n"
            "Three.\n"
            "Four.\n"
            "Note: first note.\n"
            "Five.\n"
            "Six.\n"
            "A/N: final note.\n"
            "trailer line."
        )
        assert clean_text(text) == "One.\nTwo.\nThree.\nFour.\nNote: first note.\nFive.\nSix."

    def test_end_of_chapter_tag_dropped(self):
        out = clean_text("Story one.\nStory two.\nStory three.\n— End of Chapter —")
        assert out == "Story one.\nStory two.\nStory three."

    def test_end_of_volume_is_kept_as_content(self):
        text = "Story one.\nStory two.\nStory three.\nEnd of Volume 2: The Long Winter"
        assert clean_text(text) == text


# ---------------------------------------------------------------------------
# clean_text: whitespace / idempotence
# ---------------------------------------------------------------------------


class TestCleanTextWhitespace:
    def test_normalizes_crlf_and_strips_line_whitespace(self):
        out = clean_text("Story A.  \r\n   Story B.  \r\nStory C.")
        assert out == "Story A.\nStory B.\nStory C."

    def test_blank_run_of_three_plus_collapses_to_one(self):
        out = clean_text("\n\nStory A.\n\n\n\n\n\nStory B.\n\n\n")
        assert out == "Story A.\n\nStory B."

    def test_runs_of_one_or_two_blanks_are_preserved(self):
        assert clean_text("Story A.\n\nStory B.") == "Story A.\n\nStory B."
        assert clean_text("Story A.\n\n\nStory B.") == "Story A.\n\n\nStory B."

    def test_idempotent_on_synthetic_mess(self):
        messy = (
            "Chapter 12: The Waking Fire\r\n"
            "Kira opened her eyes slowly.\n"
            "Previous Chapter\n"
            "------------------\n"
            "Read more at https://junk.example/now\n"
            "Story continues here.\n"
            "\n\n\n\n\n"
            "Author's note: thanks!\n"
            "extra note line.\n"
        )
        once = clean_text(messy)
        assert clean_text(once) == once


class TestLooksLikeLocked:
    def test_paywall_notices_detected(self):
        assert looks_like_locked("Please log in to continue reading.")
        assert looks_like_locked("This chapter is locked. Subscribe to read the rest.")

    def test_story_text_not_flagged(self):
        assert not looks_like_locked(
            "Kira opened the locked door with the brass key she had found in Dorn's satchel."
        )

    def test_empty_text_not_flagged(self):
        assert not looks_like_locked("")


# ---------------------------------------------------------------------------
# generic.extract_text
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestExtractText:
    async def test_story_extracted_and_script_style_excluded(self):
        text = await generic.extract_text(fixture("clean_article"))
        assert "Chapter 12: The Waking Fire" in text
        assert "Kira opened her eyes slowly" in text
        assert "script-secret-marker-4f2a" not in text  # <script> body
        assert "font-family" not in text                # <style> body

    async def test_extraction_failure_returns_empty_string(self):
        assert await generic.extract_text("<html><body></body></html>") == ""
        assert await generic.extract_text("<html><body><p>   </p></body></html>") == ""


# ---------------------------------------------------------------------------
# generic.fetch_chapter_generic (http.fetch_html monkeypatched — no network)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestFetchChapterGeneric:
    async def test_fields_on_clean_fixture(self, monkeypatch):
        html = fixture("clean_article")
        seen_urls: list[str] = []
        captured_kwargs: dict = {}

        async def fake_fetch(url: str, **kwargs):
            seen_urls.append(url)
            captured_kwargs.update(kwargs)
            return html

        monkeypatch.setattr(http, "fetch_html", fake_fetch)
        content = await generic.fetch_chapter_generic("https://site.example/n/1/ch12")

        assert seen_urls == ["https://site.example/n/1/ch12"]
        assert isinstance(content, ChapterContent)
        assert content.url == "https://site.example/n/1/ch12"   # passthrough
        assert content.raw_html == html                          # raw preserved
        assert content.title == "Chapter 12: The Waking Fire"    # best-effort title
        assert "Kira opened her eyes slowly" in content.cleaned_text
        assert "script-secret-marker-4f2a" not in content.cleaned_text

    async def test_messy_fixture_cleaned_end_to_end(self, monkeypatch):
        html = fixture("messy_chapter")
        monkeypatch.setattr(http, "fetch_html", _static_fetch(html))
        content = await generic.fetch_chapter_generic("https://noveldrift.example/n/salt-and-ash/ch13")
        cleaned = content.cleaned_text

        assert content.url == "https://noveldrift.example/n/salt-and-ash/ch13"
        assert content.raw_html == html
        assert content.title == "Chapter 13"
        assert "The harbor was empty when they arrived" in cleaned
        assert "She checked the chapter list twice" in cleaned  # nav phrase in prose KEPT
        assert "Dorn knelt and pressed his palm to the scorched wood" in cleaned
        for junk in (
            "Previous Chapter",
            "Next Chapter",
            "Table of Contents",
            "------------------",
            "Read more at",
            "Join our Discord",
            "Patreon",
            "Vote for us",
            "Advertisement",
            "Sponsored:",
            "* * *",
            "Author's note",
            "Next chapter will be longer",
            "End of Chapter",
        ):
            assert junk not in cleaned

    async def test_nav_only_fixture_raises_empty_content(self, monkeypatch):
        html = fixture("nav_only")
        monkeypatch.setattr(http, "fetch_html", _static_fetch(html))
        url = "https://noveldrift.example/n/salt-and-ash/ch12"
        with pytest.raises(ScrapeError) as excinfo:
            await generic.fetch_chapter_generic(url)
        assert excinfo.value.code == ScrapeErrorCode.EMPTY_CONTENT
        assert excinfo.value.url == url

    async def test_single_newlines_promoted_to_paragraphs(self, monkeypatch):
        """Regression: trafilatura emits ONE line per paragraph; the chapter
        body must store blank-line breaks or every EPUB/PDF/reader paragraph
        splitter collapses it into one blob ("original has no formatting")."""
        html = "<html><body><article>" \
               "<p>First paragraph of the story.</p>" \
               "<p>Second paragraph, still the story.</p>" \
               "<p>Third paragraph.</p></article></body></html>"
        monkeypatch.setattr(http, "fetch_html", _static_fetch(html))
        content = await generic.fetch_chapter_generic("https://noveldrift.example/n/para/ch1")
        assert "\n\n" in content.cleaned_text
        paragraphs = content.cleaned_text.split("\n\n")
        assert len(paragraphs) >= 2
        assert "First paragraph of the story." in paragraphs[0]

    async def test_http_scrape_error_propagates_unchanged(self, monkeypatch):
        async def fake_fetch(url: str, **kwargs):
            raise ScrapeError(ScrapeErrorCode.HTTP_404, "HTTP 404", url=url)

        monkeypatch.setattr(http, "fetch_html", fake_fetch)
        with pytest.raises(ScrapeError) as excinfo:
            await generic.fetch_chapter_generic("https://site.example/missing")
        assert excinfo.value.code == ScrapeErrorCode.HTTP_404


# ---------------------------------------------------------------------------
# playwright_scraper.render_and_extract (fake session — no browser launch)
# ---------------------------------------------------------------------------


class FakeSession:
    """Stand-in for BrowserSession: returns fixture HTML or raises."""

    def __init__(self, html: Optional[str] = None, error: Optional[BaseException] = None):
        self.html = html
        self.error = error
        self.rendered_urls: list[str] = []

    async def render_html(self, url: str, **kwargs):
        self.rendered_urls.append(url)
        if self.error is not None:
            raise self.error
        return self.html or ""


@pytest.mark.asyncio
class TestPlaywrightScraper:
    async def test_render_and_extract_returns_chapter(self):
        html = fixture("rendered_js")
        session = FakeSession(html=html)
        content = await render_and_extract("https://spa.example/chapter-14", session=session)
        assert session.rendered_urls == ["https://spa.example/chapter-14"]
        assert isinstance(content, ChapterContent)
        assert content.url == "https://spa.example/chapter-14"
        assert content.raw_html == html
        assert content.title == "Chapter 14: The Long Dark"
        assert "the passage opened onto a stair" in content.cleaned_text

    async def test_parity_with_generic_pipeline_on_same_html(self):
        html = fixture("rendered_js")
        session = FakeSession(html=html)
        via_browser = await render_and_extract("https://spa.example/chapter-14", session=session)
        text = await generic.extract_text(html)
        assert via_browser.cleaned_text == clean_text(text)

    async def test_empty_rendered_content_raises_empty_content(self):
        session = FakeSession(html=fixture("nav_only"))
        with pytest.raises(ScrapeError) as excinfo:
            await render_and_extract("https://spa.example/locked", session=session)
        assert excinfo.value.code == ScrapeErrorCode.EMPTY_CONTENT

    async def test_builtin_timeout_maps_to_timeout_code(self):
        session = FakeSession(error=asyncio.TimeoutError())
        with pytest.raises(ScrapeError) as excinfo:
            await render_and_extract("https://spa.example/slow", session=session)
        assert excinfo.value.code == ScrapeErrorCode.TIMEOUT

    async def test_playwright_timeout_maps_to_timeout_code(self):
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError

        session = FakeSession(error=PlaywrightTimeoutError("render exceeded 30000ms"))
        with pytest.raises(ScrapeError) as excinfo:
            await render_and_extract("https://spa.example/slow", session=session)
        assert excinfo.value.code == ScrapeErrorCode.TIMEOUT

    async def test_generic_exception_maps_to_unknown_code(self):
        session = FakeSession(error=RuntimeError("target page crashed"))
        with pytest.raises(ScrapeError) as excinfo:
            await render_and_extract("https://spa.example/crash", session=session)
        assert excinfo.value.code == ScrapeErrorCode.UNKNOWN
        assert "target page crashed" in excinfo.value.message

    async def test_scrape_error_propagates_unchanged(self):
        session = FakeSession(error=ScrapeError(ScrapeErrorCode.CLOUDFLARE_BLOCK, "blocked"))
        with pytest.raises(ScrapeError) as excinfo:
            await render_and_extract("https://spa.example/cf", session=session)
        assert excinfo.value.code == ScrapeErrorCode.CLOUDFLARE_BLOCK

    async def test_global_session_used_when_none_given(self, monkeypatch):
        html = fixture("rendered_js")
        session = FakeSession(html=html)
        monkeypatch.setattr("scraper.playwright_scraper.get_browser_session", lambda: session)
        content = await render_and_extract("https://spa.example/chapter-14")
        assert session.rendered_urls == ["https://spa.example/chapter-14"]
        assert content.cleaned_text == clean_text(await generic.extract_text(html))

    async def test_fetch_chapter_playwright_alias(self):
        assert fetch_chapter_playwright is render_and_extract
