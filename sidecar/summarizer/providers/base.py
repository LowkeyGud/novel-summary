"""Provider abstraction for web AI chat sites (B1).

A provider knows how to drive ONE kind of chat interface. Everything
site-specific comes from the configured selectors — the interface below is
deliberately minimal so any selector-driven implementation (or a test fake)
plugs into the same batcher.

Lifecycle helpers ``create_new_chat`` / ``close_chat`` are concrete: the
batcher calls them per group (one chat per group of ≤ 10 chapters), while
the four abstract methods carry the site-specific automation.
"""

from __future__ import annotations

import asyncio
import sys
from abc import ABC, abstractmethod
from typing import Any, Optional

from logging_config import get_logger
from summarizer.errors import FATAL_ERRORS

logger = get_logger("sidecar.summarizer.providers")

#: Tabs left open for a human step (sign-in / CAPTCHA / block), keyed by
#: provider profile. Multi-provider runs can hit a wall on two sites at
#: once; each keeps its own rescue tab. ``"default"`` preserves the
#: legacy single-page behavior for providers without a profile id.
_HUMAN_STEP_PAGES: dict = {}


def _human_step_key_for(config: Any) -> str:
    return str(
        getattr(config, "profile_dir", None)
        or getattr(config, "id", None)
        or "default"
    )


async def release_human_step_page(key: Optional[str] = None) -> bool:
    """Close preserved human-step tab(s). Idempotent.

    With ``key`` only that provider's tab is closed; without, all.
    """
    if key is not None:
        page = _HUMAN_STEP_PAGES.pop(key, None)
        pages = [page] if page is not None else []
    else:
        pages = list(_HUMAN_STEP_PAGES.values())
        _HUMAN_STEP_PAGES.clear()
    if not pages:
        return False
    for page in pages:
        try:
            await page.close()
        except Exception:
            pass
    return True


def preserved_human_step_page(key: Optional[str] = None) -> Optional[Any]:
    """The tab preserved for a human step (tests/introspection).

    Without a key, returns the most recently preserved tab (legacy
    single-provider semantics for existing callers/tests).
    """
    if key is not None:
        return _HUMAN_STEP_PAGES.get(key)
    if not _HUMAN_STEP_PAGES:
        return None
    return next(reversed(_HUMAN_STEP_PAGES.values()))


def _preserve_for_human(page: Any, key: str = "default") -> None:
    """Keep the tab a human must act in (sign in / solve a challenge).

    Closing it would make the error message ("sign in inside the browser
    window") impossible to follow. A previous tab for the SAME provider
    is closed so a retry cannot pile up tabs; other providers' tabs are
    untouched.
    """
    if page is None:
        return
    previous = _HUMAN_STEP_PAGES.get(key)
    _HUMAN_STEP_PAGES[key] = page
    if previous is not None and previous is not page:
        try:
            asyncio.ensure_future(_close_quietly(previous))
        except Exception:
            pass
    logger.warning("human step required — the browser tab is kept open")


async def _close_quietly(page: Any) -> None:
    """Best-effort page close that survives task cancellation.

    ``asyncio.shield`` lets the close FINISH even when the calling lane task
    is being cancelled (user pause mid-run): without it, up to N parallel
    tabs leaked open on every pause — each subsequent pause/retry piled on
    more. Any error (dead page, cancelled caller) is swallowed: closing a
    chat page is housekeeping, never a chapter outcome.
    """
    if page is None:
        return
    try:
        await asyncio.shield(page.close())
    except (Exception, asyncio.CancelledError):
        pass


class WebAIProvider(ABC):
    """Drive a free web AI chat interface through Playwright — no API calls."""

    @abstractmethod
    async def create_chat(self, page: Any) -> None:
        """Prepare a freshly opened page into a ready-to-type chat.

        Navigates to the provider URL, opens a new conversation when the
        site needs it, and raises ``LoginRequiredError`` when the page says
        the user is not signed in.
        """

    @abstractmethod
    async def send_message(self, page: Any, text: str) -> None:
        """Type ``text`` into the chat input and submit it.

        Raises ``SelectorsStaleError`` when no configured input alternative
        matches, and captcha/block errors when the page shows a wall.
        """

    @abstractmethod
    async def wait_for_response(self, page: Any, timeout_ms: int) -> str:
        """Block until the assistant's answer is complete; return its text.

        Completion detection and extraction live in ``summarizer.extractor``.
        Raises ``ResponseTimeoutError`` / ``EmptyResponseError`` /
        ``SelectorsStaleError`` per the stable error vocabulary.
        """

    @abstractmethod
    async def is_logged_in(self, page: Any) -> bool:
        """Whether the site is usable for a run right now.

        Heuristic (provider-agnostic, no hardcoded site identity): a visible
        login indicator ⇒ signed in; else a visible chat input ⇒ usable
        (sites gate their composer on login, EXCEPT guest-capable ones like
        ChatGPT's landing page, where anonymous chat works while signed
        out — :meth:`looks_signed_out` reports that case informationally);
        else not signed in.
        """

    async def looks_signed_out(self, page: Any) -> bool:
        """Informational: the page shows a Log in / Sign up / Sign in control.

        Guest-capable sites show these while perfectly usable, so this must
        never gate a run — it only refines doctor/health messaging. The base
        implementation probes common English affordances; providers may
        override.
        """
        return False

    # -- lifecycle helpers used by the batcher -----------------------------

    async def create_new_chat(self, context: Optional[Any] = None) -> Any:
        """Open a page and prepare it as a fresh chat (one per group).

        ``context`` — a Playwright browser context to open the page on.
        Without one, the provider uses the shared :mod:`summarizer.browser`
        manager (a single visible window per process).

        A failure (including cancellation mid-preparation — a pause arriving
        while tabs are still being opened) closes the half-ready page before
        propagating, so an interrupted run never leaks open tabs.

        EXCEPTION: a human step (login wall, CAPTCHA, block) keeps its tab
        open — that tab is where the user must act before resuming.
        """
        # A new attempt supersedes this provider's preserved sign-in
        # window (other providers' rescue tabs stay open).
        await release_human_step_page(
            _human_step_key_for(getattr(self, "config", None))
        )
        if context is not None:
            page = await context.new_page()
        else:
            from summarizer.browser import browser_manager

            cfg = getattr(self, "config", None)
            profile_id = getattr(cfg, "profile_dir", None) or getattr(cfg, "id", None)
            session = await browser_manager.get_session(profile_id=profile_id)
            page = await session.context.new_page()
        try:
            await self.create_chat(page)
        except FATAL_ERRORS:
            _preserve_for_human(page, _human_step_key_for(getattr(self, "config", None)))
            raise
        except BaseException:
            await _close_quietly(page)
            raise
        return page

    async def close_chat(self, page: Any) -> None:
        """Close the chat page (ARCHIVING). Context stays alive."""
        await _close_quietly(page)

    # -- tab hygiene helpers (used by the batcher between chapters) --------

    async def is_page_usable(self, page: Any) -> bool:
        """True when this chat tab can accept another prompt right now.

        A closed page (user closed the tab, renderer crashed) must never be
        reused; the batcher rotates the lane onto a fresh chat instead. The
        default only checks liveness — selector-driven providers also verify
        their composer still matches.
        """
        if page is None:
            return False
        is_closed = getattr(page, "is_closed", None)
        if callable(is_closed):
            try:
                return not bool(is_closed())
            except Exception:
                return False
        return True

    async def recover_chat(self, page: Any) -> bool:
        """Best-effort recovery after a stalled response; never raises.

        Returns True when the tab looks usable for the chapter's one retry.
        A provider whose site exposes a stop control overrides this to click
        it first (a hung stream locks the composer).
        """
        return await self.is_page_usable(page)

    async def capture_response_html(self, page: Any) -> str:
        """Rendered HTML of the last response (rich-formatting capture).

        Called by the batcher right after :meth:`wait_for_response` succeeded,
        while the answer is still the newest thing in the chat. The default
        returns "" (plain-text-only capture) so minimal implementations and
        test fakes keep working; selector-driven providers override it to read
        the configured response container's innerHTML.
        """
        return ""
