"""Playwright persistent-context manager — system Edge/Chrome, HEADED.

Frozen policy (Phase 0 + Phase 1): the automation browser is NEVER headless
by default because headless mode triggers bot checks on target sites. The
only headless path is the explicit ``NOVEL_SUMMARY_SCRAPER_HEADLESS=1``
debug escape hatch (or ``headless=True`` constructor arg).

No stealth hacks and no CAPTCHA-bypass libraries are ever used. A human check
cannot be solved in a headless window, so when one appears while scraping
headless the session ESCALATES: it relaunches the SAME persistent profile
visibly, opens the blocked URL and waits (``CHALLENGE_WAIT_SECONDS``, polled
every ``CHALLENGE_POLL_SECONDS``) for the user to solve it. Solved → scraping
continues in that visible window (and later runs reuse the clearance cookies
through the persistent profile). Not solved in time → the tab is left open and
``ScrapeError(CLOUDFLARE_BLOCK)`` pauses the job, exactly as before.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Optional

from browser_registry import resolve_browser
from logging_config import get_logger
from scraper.errors import ScrapeError, ScrapeErrorCode, looks_like_captcha
from scraper.paths import data_dir, scraper_profile_dir

logger = get_logger("sidecar.scraper.browser")

_CHANNEL_FALLBACK = ("msedge", "chrome")  # Windows 10 ships Edge; Chrome optional

#: How long an escalated (visible) challenge window waits for the user before
#: the scrape pauses. Bounded so an away user's job parks in PAUSED instead of
#: hanging the scrape loop (pause/cancel intents are only observed at chapter
#: boundaries). Override with ``NOVEL_SUMMARY_CHALLENGE_WAIT_S``.
CHALLENGE_WAIT_SECONDS = float(os.environ.get("NOVEL_SUMMARY_CHALLENGE_WAIT_S", "180"))
CHALLENGE_POLL_SECONDS = 2.0


class BrowserSession:
    """Long-lived persistent browser context (one per sidecar process).

    Round 1: the browser honours the stored ``browser.scraper_choice`` —
    auto (Edge first, Chrome second), an explicit detected install, or a
    custom executable. An explicit browser isolates its persistent profile
    (``scraper-profile-<id>``) so switching never loses site logins.
    """

    def __init__(
        self,
        profile_dir: Optional[Path] = None,
        headless: Optional[bool] = None,
        *,
        channel: Optional[str] = None,
        executable_path: Optional[str] = None,
    ) -> None:
        if headless is None:
            headless = os.environ.get("NOVEL_SUMMARY_SCRAPER_HEADLESS", "").strip() == "1"
        self._requested_profile_dir = Path(profile_dir) if profile_dir else None
        self.profile_dir = self._requested_profile_dir or scraper_profile_dir()
        self.headless = headless
        self._channel = channel
        self._executable_path = executable_path
        self._playwright = None
        self._context = None
        self._lock = asyncio.Lock()

    def _resolve_choice(self) -> None:
        """Apply the stored scraper choice when the caller set none.

        The settings row is read directly (no repo dependency) and a broken
        choice falls back to auto inside :func:`resolve_browser`.
        """
        if self._channel is not None or self._executable_path is not None:
            return
        resolved = resolve_browser("scraper")
        self._channel = resolved.channel
        self._executable_path = resolved.executable_path
        if resolved.source != "auto" and self._requested_profile_dir is None:
            # Per-browser persistent profile: logins survive switches.
            self.profile_dir = data_dir() / f"scraper-profile-{resolved.profile_suffix}"
            logger.info("scraper browser: %s (profile %s)", resolved.label, self.profile_dir.name)

    @property
    def started(self) -> bool:
        return self._context is not None

    async def start(self) -> None:
        """Launch the persistent context once (idempotent)."""
        async with self._lock:
            if self._context is not None:
                return
            from playwright.async_api import async_playwright  # lazy: heavy import

            self._resolve_choice()
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            self._playwright = await async_playwright().start()
            last_error: Optional[Exception] = None
            if self._executable_path:
                try:
                    self._context = await self._playwright.chromium.launch_persistent_context(
                        str(self.profile_dir),
                        executable_path=self._executable_path,
                        headless=self.headless,
                        viewport={"width": 1280, "height": 800},
                    )
                except Exception as exc:
                    last_error = exc
            else:
                channels = (self._channel,) if self._channel in _CHANNEL_FALLBACK else _CHANNEL_FALLBACK
                for channel in channels:
                    try:
                        self._context = await self._playwright.chromium.launch_persistent_context(
                            str(self.profile_dir),
                            channel=channel,
                            headless=self.headless,
                            viewport={"width": 1280, "height": 800},
                        )
                        break
                    except Exception as exc:  # channel not installed — try next
                        last_error = exc
            if self._context is None:
                await self.stop()
                raise ScrapeError(
                    ScrapeErrorCode.UNKNOWN,
                    f"could not launch the configured browser: {last_error}",
                )

    async def render_html(
        self,
        url: str,
        *,
        wait_until: str = "networkidle",
        timeout_ms: int = 30_000,
    ) -> str:
        """Open ``url`` in a fresh tab, wait for DOM settle, return rendered HTML.

        If a Cloudflare/CAPTCHA challenge page is present after load:

        * headless — escalate to a visible window on the same persistent
          profile, hand the URL to the user and wait for the check to clear.
          Solved → return the unblocked HTML. Still blocked → the tab stays
          open and ``ScrapeError(CLOUDFLARE_BLOCK)`` pauses the job.
        * headed — the tab is left open and ``ScrapeError(CLOUDFLARE_BLOCK)``
          is raised so the user can solve it manually and resume.
        """
        await self.start()
        assert self._context is not None
        page = await self._context.new_page()
        keep_open = False
        try:
            try:
                await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            except Exception as exc:
                # ``networkidle`` is only a "page settled" heuristic: pages with
                # ads, analytics or a challenge poll never go idle, so a settle
                # timeout must not skip the challenge check below.
                from playwright.async_api import TimeoutError as PlaywrightTimeoutError

                if wait_until != "networkidle" or not isinstance(
                    exc, PlaywrightTimeoutError
                ):
                    raise
                logger.info(
                    "page did not reach networkidle in %dms — inspecting the DOM",
                    timeout_ms,
                )
            html = await page.content()
            challenge = looks_like_captcha(html)
            if challenge is not None:
                keep_open = True  # never close a block tab behind the user's back
                if self.headless:
                    page, html = await self._handoff_to_visible_window(
                        url, challenge, timeout_ms=timeout_ms
                    )
                    await page.close()
                    page = None  # old headless tab retired with its context
                    keep_open = False
                    return html
                raise ScrapeError(
                    ScrapeErrorCode.CLOUDFLARE_BLOCK,
                    f"{challenge} challenge detected — solve it in the visible browser window, then resume",
                    url=url,
                    challenge_kind=challenge,
                )
            return html
        finally:
            if not keep_open and page is not None:
                await page.close()

    async def render_with_load_more(
        self,
        url: str,
        *,
        load_more_selector: str,
        max_clicks: int = 50,
        wait_ms: int = 800,
        timeout_ms: int = 30_000,
    ) -> str:
        """Render ``url`` and click ``load_more_selector`` until exhausted."""
        await self.start()
        assert self._context is not None
        page = await self._context.new_page()
        keep_open = False
        try:
            await page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            html = await page.content()
            challenge = looks_like_captcha(html)
            if challenge is not None:
                keep_open = True
                if not self.headless:
                    raise ScrapeError(
                        ScrapeErrorCode.CLOUDFLARE_BLOCK,
                        f"{challenge} challenge detected — solve it in the visible browser window, then resume",
                        url=url,
                        challenge_kind=challenge,
                    )
                # Headless: escalate and keep working on the visible tab.
                page, html = await self._handoff_to_visible_window(
                    url, challenge, timeout_ms=timeout_ms
                )
                keep_open = False

            stagnant = 0
            prev_len = len(html)
            for _ in range(max_clicks):
                locator = page.locator(load_more_selector).first
                if await locator.count() == 0:
                    break
                if not await locator.is_visible() or not await locator.is_enabled():
                    break
                await locator.click()
                await page.wait_for_timeout(wait_ms)
                html = await page.content()
                if len(html) <= prev_len:
                    stagnant += 1
                    if stagnant >= 2:
                        break
                else:
                    stagnant = 0
                    prev_len = len(html)
            return html
        finally:
            if not keep_open:
                await page.close()

    async def open_for_human_verification(
        self,
        url: str,
        *,
        timeout_ms: int = 30_000,
    ) -> None:
        """Open ``url`` in a visible tab and leave it open for manual solving."""
        await self.escalate_to_visible()
        assert self._context is not None
        page = await self._context.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

    async def escalate_to_visible(self) -> None:
        """Relaunch the persistent context HEADED (no-op when already headed).

        A human check can only be solved in a visible window. The SAME
        persistent profile is reused, so the clearance cookies earned by
        solving it also unblock later headless runs. The browser stays visible
        for the remainder of this process run — dropping straight back to
        headless would only be challenged again a chapter or two later.
        """
        async with self._lock:
            if not self.headless:
                return
            logger.warning(
                "challenge while scraping headless — reopening the browser visibly"
            )
            await self._shutdown_context()
            self.headless = False
        await self.start()

    async def _shutdown_context(self) -> None:
        """Close the context/driver (safe to call multiple times)."""
        if self._context is not None:
            try:
                await self._context.close()
            finally:
                self._context = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            finally:
                self._playwright = None

    async def _handoff_to_visible_window(
        self,
        url: str,
        challenge: str,
        *,
        timeout_ms: int,
    ) -> tuple[object, str]:
        """Give a headless challenge to a visible window on the same profile.

        Returns ``(page, html)`` once the check is cleared. When it is still
        unsolved after ``CHALLENGE_WAIT_SECONDS`` the tab is deliberately left
        open and ``ScrapeError(CLOUDFLARE_BLOCK)`` is raised so the job pauses
        and can be resumed after the user finishes solving.
        """
        await self.escalate_to_visible()
        assert self._context is not None
        page = await self._context.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        deadline = time.monotonic() + CHALLENGE_WAIT_SECONDS
        logger.warning(
            "%s challenge in headless mode — solve it in the opened window; "
            "waiting up to %.0fs before pausing the job",
            challenge,
            CHALLENGE_WAIT_SECONDS,
        )
        while True:
            try:
                html = await page.content()
            except Exception:  # window closed mid-wait — let the job pause
                break
            if looks_like_captcha(html) is None:
                logger.info("challenge solved — continuing the scrape visibly")
                return page, html
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(CHALLENGE_POLL_SECONDS)
        logger.warning(
            "challenge still unsolved after %.0fs — leaving the window open "
            "and pausing the job",
            CHALLENGE_WAIT_SECONDS,
        )
        raise ScrapeError(
            ScrapeErrorCode.CLOUDFLARE_BLOCK,
            f"{challenge} challenge detected — solve it in the visible browser window, then resume",
            url=url,
            challenge_kind=challenge,
        )

    async def stop(self) -> None:
        """Shut the browser down (safe to call multiple times)."""
        await self._shutdown_context()


_session: Optional[BrowserSession] = None


def get_browser_session() -> BrowserSession:
    """Process-wide session (tests may replace it via ``set_browser_session``)."""
    global _session
    if _session is None:
        _session = BrowserSession()
    return _session


def set_browser_session(session: Optional[BrowserSession]) -> None:
    """Replace/clear the process-wide session (tests, shutdown hooks)."""
    global _session
    _session = session
