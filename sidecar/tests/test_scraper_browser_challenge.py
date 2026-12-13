"""Headless challenge escalation tests for the scraper browser session.

A human check cannot be solved in a headless window, so ``BrowserSession``
relaunches the same persistent profile visibly, opens the blocked URL, and
waits for the check to clear. These tests drive the real ``BrowserSession``
against the fake Playwright surface — no browser is ever launched.
"""

from __future__ import annotations

import pytest

from scraper import browser as browser_mod
from scraper.browser import BrowserSession
from scraper.errors import ScrapeError, ScrapeErrorCode
from tests.fake_browser import FakePage, FakePlaywright

CHALLENGE_HTML = (
    "<html><head><title>Just a moment...</title></head>"
    "<body><div class='cf-turnstile'>Checking your browser</div></body></html>"
)
CHAPTER_HTML = "<html><body><article><h1>Chapter</h1><p>Story prose.</p></article></body></html>"

URL = "https://example.com/novel/chapter-1"


class _Driver:
    """Minimal stand-in for the ``async_playwright()`` driver object."""

    def __init__(self, playwright: FakePlaywright) -> None:
        self._playwright = playwright

    async def start(self) -> FakePlaywright:
        return self._playwright


@pytest.fixture()
def fake_playwright(monkeypatch) -> FakePlaywright:
    pw = FakePlaywright()
    ctx = pw.chromium.context
    pw.chromium.launch_paths = []  # type: ignore[attr-defined]

    # BrowserSession passes the profile dir POSITIONALLY; the shared fake only
    # accepts keyword arguments, so record both shapes here.
    async def launch(path, **kwargs):
        pw.chromium.launch_kwargs = kwargs
        pw.chromium.launch_paths.append(path)  # type: ignore[attr-defined]
        return ctx

    pw.chromium.launch_persistent_context = launch  # type: ignore[assignment]
    monkeypatch.setattr("playwright.async_api.async_playwright", lambda: _Driver(pw))
    return pw


def _session(tmp_path, *, headless: bool) -> BrowserSession:
    return BrowserSession(
        profile_dir=tmp_path / "profile",
        headless=headless,
        channel="msedge",
    )


async def test_headless_challenge_escalates_to_visible_and_continues(
    fake_playwright, tmp_path, monkeypatch
) -> None:
    ctx = fake_playwright.chromium.context
    ctx.queue_page(FakePage(html=CHALLENGE_HTML))
    ctx.queue_page(FakePage(html=CHAPTER_HTML))
    monkeypatch.setattr(browser_mod, "CHALLENGE_POLL_SECONDS", 0)

    session = _session(tmp_path, headless=True)
    try:
        html = await session.render_html(URL)
    finally:
        await session.stop()

    assert html == CHAPTER_HTML
    assert session.headless is False
    # The second launch (the escalation) is a VISIBLE window on same profile.
    assert fake_playwright.chromium.launch_kwargs["headless"] is False
    assert fake_playwright.chromium.launch_paths == [  # type: ignore[attr-defined]
        str(tmp_path / "profile"),
        str(tmp_path / "profile"),
    ]
    # The escalated tab was re-navigated to the blocked URL and then closed.
    assert [page.goto_calls for page in ctx.opened] == [[URL], [URL]]
    assert ctx.opened[-1].closed is True


async def test_unsolved_headless_challenge_pauses_and_leaves_tab_open(
    fake_playwright, tmp_path, monkeypatch
) -> None:
    ctx = fake_playwright.chromium.context
    ctx.queue_page(FakePage(html=CHALLENGE_HTML))
    ctx.queue_page(FakePage(html=CHALLENGE_HTML))  # the visible tab stays blocked
    monkeypatch.setattr(browser_mod, "CHALLENGE_WAIT_SECONDS", 0.0)
    monkeypatch.setattr(browser_mod, "CHALLENGE_POLL_SECONDS", 0)

    session = _session(tmp_path, headless=True)
    try:
        with pytest.raises(ScrapeError) as excinfo:
            await session.render_html(URL)
    finally:
        await session.stop()

    assert excinfo.value.code == ScrapeErrorCode.CLOUDFLARE_BLOCK
    assert excinfo.value.challenge_kind == "cloudflare"
    assert session.headless is False
    # The visible tab is deliberately left open so the user can finish solving.
    assert ctx.opened[-1].closed is False


async def test_headed_challenge_stays_open_without_relaunch(
    fake_playwright, tmp_path
) -> None:
    ctx = fake_playwright.chromium.context
    ctx.queue_page(FakePage(html=CHALLENGE_HTML))

    session = _session(tmp_path, headless=False)
    try:
        with pytest.raises(ScrapeError) as excinfo:
            await session.render_html(URL)
    finally:
        await session.stop()

    assert excinfo.value.code == ScrapeErrorCode.CLOUDFLARE_BLOCK
    assert len(ctx.opened) == 1  # no escalation relaunch
    assert ctx.opened[0].closed is False  # tab left open for the human
