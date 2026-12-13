"""Fake Playwright surface for the summarizer test suite.

The provider/health/doctor/extractor code touches a deliberately narrow
page interface — ``goto``, ``locator(sel).count()/first.is_visible()``,
``fill``, ``click``, ``press``, ``content``, ``evaluate``, and
``wait_for_function``. :class:`FakePage` models exactly that with a
declarative selector map, so tests simulate chat sites (and their
redesigns) without any real browser.

Everything runs on virtual time: :class:`VirtualClock` + a virtual sleeper
make the guard, extractor and batcher deterministic with zero real waiting.
"""

from __future__ import annotations

import json
import re
from collections import deque
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Virtual time
# ---------------------------------------------------------------------------


class VirtualClock:
    """Monotonic clock advanced explicitly (or by the virtual sleeper)."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def virtual_sleeper(self):
        """An async sleeper that just moves virtual time forward."""

        async def _sleep(seconds: float) -> None:
            self.advance(max(0.0, seconds))

        return _sleep


# ---------------------------------------------------------------------------
# Locator / page fakes
# ---------------------------------------------------------------------------


class FakeLocator:
    def __init__(self, page: "FakePage", selector: str) -> None:
        self._page = page
        self.selector = selector

    @property
    def first(self) -> "FakeLocator":
        return self

    @property
    def last(self) -> "FakeLocator":
        return self

    async def count(self) -> int:
        return self._page.count_for(self.selector)

    async def is_visible(self) -> bool:
        if self._page.count_for(self.selector) <= 0:
            return False
        return self._page.visible.get(self.selector, True)

    async def is_enabled(self) -> bool:
        return self._page.enabled.get(self.selector, True)

    async def fill(self, text: str) -> None:
        self._page.fills.append((self.selector, text))

    async def click(self, timeout: int = 0) -> None:
        self._page.clicks.append(self.selector)

    async def press(self, key: str) -> None:
        self._page.presses.append((self.selector, key))


class FakePage:
    """A chat page driven by a declarative selector map.

    Args:
        selector_counts: ``{css_selector: element_count}`` — the page's DOM.
        visible: selectors whose first element is visible (default: all
            counted elements are visible).
        html: what ``content()`` returns (block-wall detection scans it).
    """

    def __init__(
        self,
        selector_counts: Optional[Dict[str, int]] = None,
        visible: Optional[Dict[str, bool]] = None,
        html: str = "<html><body>fixture</body></html>",
    ) -> None:
        self.selector_counts: Dict[str, int] = dict(selector_counts or {})
        self.visible: Dict[str, bool] = dict(visible or {})
        #: Selectors whose first element is disabled/readonly (readiness).
        self.enabled: Dict[str, bool] = {}
        self.html = html
        self.current_text = ""
        #: Visible body text for wall/readiness probes. None = derive from
        #: ``html``; "" = genuinely empty (a real browser's blank body).
        self.visible_text: Optional[str] = None
        #: Round 1 region probe state. ``limit_regions`` entries mirror the
        #: ``__nsLimitRegions`` probe result shape:
        #: ``{"selector", "text", "visible", "dialog"}`` — a region counts
        #: only when its selector is among the requested ones and visible.
        self.limit_regions: List[dict] = []
        #: Composer disabled state reported by the region probe.
        self.input_disabled: bool = False
        #: Text OUTSIDE message containers for the ``__nsExcludedText``
        #: probe. None = derive from ``html``/``visible_text`` (pages with
        #: no message containers read identically either way).
        self.excluded_visible_text: Optional[str] = None
        #: Page URL (diagnostics only).
        self.url = "https://fake.example/"
        #: ``reload()`` calls (readiness retries once on timeout).
        self.reload_calls: List[dict] = []
        self.reload_error: Optional[BaseException] = None
        # Primary completion signal behaviour: "never" (default — models a
        # site where the observer predicate never passes, so the stability
        # fallback wins), "immediate" (observer signal fires), or
        # "error" (wait_for_function blows up).
        self.primary_behavior = "never"
        self.goto_calls: List[str] = []
        self.closed = False
        self.fills: List[tuple] = []
        self.clicks: List[str] = []
        self.presses: List[tuple] = []
        self.evaluate_calls: List[tuple] = []
        self.screenshots: List[str] = []
        self.wait_for_function_calls: List[dict] = []

    # -- navigation / content ----------------------------------------------

    def count_for(self, selector: str) -> int:
        """Current element count for one selector (override for hydration)."""
        return int(self.selector_counts.get(selector, 0))

    async def goto(self, url: str, timeout: int = 0, wait_until: str = "load") -> None:
        self.goto_calls.append(url)

    async def reload(self, timeout: int = 0, wait_until: str = "load") -> None:
        self.reload_calls.append({"timeout": timeout, "wait_until": wait_until})
        if self.reload_error is not None:
            raise self.reload_error

    async def content(self) -> str:
        return self.html

    async def close(self) -> None:
        self.closed = True

    async def screenshot(self, path: str = "", full_page: bool = False) -> None:
        self.screenshots.append(path)
        with open(path, "wb") as fh:  # tiny marker file for artifact checks
            fh.write(b"fake-png")

    # -- locator -------------------------------------------------------------

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self, selector)

    # -- scripting -------------------------------------------------------------

    async def evaluate(self, js: str, arg: Any = None) -> Any:
        self.evaluate_calls.append((js, arg))
        if "__nsObserverInstalled" in js:
            return True  # observer installation
        if "__nsLimitRegions" in js:
            requested = list((arg or {}).get("regions") or [])
            regions = [
                {
                    "selector": r.get("selector"),
                    "text": r.get("text", ""),
                    "visible": True,
                    "dialog": bool(r.get("dialog", False)),
                }
                for r in self.limit_regions
                if r.get("selector") in requested and r.get("visible", True)
            ]
            return {"regions": regions, "input_disabled": self.input_disabled}
        if "__nsExcludedText" in js:
            if self.excluded_visible_text is not None:
                return self.excluded_visible_text
            if self.visible_text is not None:
                return self.visible_text  # pages without containers: identical
            return re.sub(r"<[^>]+>", " ", self.html)  # fake visible text
        if "document.body && document.body.innerText" in js:
            if self.visible_text is not None:
                return self.visible_text  # readiness/wall probe
            return re.sub(r"<[^>]+>", " ", self.html)  # fake visible text
        if "el.disabled || el.readOnly" in js:
            return self.enabled.get(str(arg), True)  # composer editable probe
        if "innerText" in js or "textContent" in js:
            return self.current_text  # reader call (extractor)
        return None

    async def wait_for_function(self, js: str, timeout: int = 0, polling: Any = None) -> Any:
        self.wait_for_function_calls.append({"timeout": timeout, "polling": polling})
        if self.primary_behavior == "immediate":
            return True
        if self.primary_behavior == "pend":
            import asyncio

            await asyncio.Event().wait()  # never resolves — cancelled by the race
        if self.primary_behavior == "error":
            raise RuntimeError("primary wait_for_function exploded")
        raise TimeoutError("fake: primary signal never fires")


class FakeContext:
    """Browser context handing out scripted pages."""

    def __init__(self, pages: Optional[List[FakePage]] = None) -> None:
        self._pages = deque(pages or [])
        self.opened: List[FakePage] = []
        self.closed = False
        self.event_handlers: Dict[str, List[Any]] = {}

    def on(self, event: str, handler: Any) -> None:
        """Record an event handler (real Playwright contexts support .on)."""
        self.event_handlers.setdefault(event, []).append(handler)

    def fire_close(self) -> None:
        """Simulate the user closing the browser window / a crash."""
        self.closed = True
        for handler in self.event_handlers.get("close", []):
            handler()

    def queue_page(self, page: FakePage) -> None:
        self._pages.append(page)

    async def new_page(self) -> FakePage:
        page = self._pages.popleft() if self._pages else FakePage()
        self.opened.append(page)
        return page

    async def close(self) -> None:
        self.fire_close()


class FakeChromium:
    """Records launch_persistent_context arguments (browser manager tests)."""

    def __init__(self, context: Optional[FakeContext] = None) -> None:
        self.context = context or FakeContext()
        self.launch_kwargs: Optional[dict] = None

    async def launch_persistent_context(self, **kwargs: Any) -> FakeContext:
        self.launch_kwargs = kwargs
        return self.context


class FakePlaywright:
    def __init__(self) -> None:
        self.chromium = FakeChromium()
        self.stopped = False

    async def stop(self) -> None:
        self.stopped = True


# ---------------------------------------------------------------------------
# Provider-side fake (batcher tests) — implements the WebAIProvider surface
# ---------------------------------------------------------------------------


class FakeProvider:
    """Scripted provider: no Playwright, deterministic responses.

    Args:
        responses: one entry per expected ``wait_for_response`` call —
            either a response text (success) or an exception instance
            (failure). Empty tail repeats the last entry.
        fail_extraction_for: chapter indexes whose wait_for_response raises
            once (per attempt) before succeeding — models a flaky chapter.
    """

    def __init__(
        self,
        responses: Optional[List[Any]] = None,
        *,
        chats: Optional[List[FakePage]] = None,
    ) -> None:
        self.responses = list(responses or [])
        self._response_cursor = 0
        self.chats = list(chats or [])
        self._chat_cursor = 0
        self.created_pages: List[Any] = []
        self.closed_pages: List[Any] = []
        self.sent: List[tuple] = []  # (page, prompt)
        self.waits: List[int] = []

    def _next_response(self, index: int) -> Any:
        if index < len(self.responses):
            return self.responses[index]
        if self.responses:
            return self.responses[-1]
        return ""

    async def create_chat(self, page: Any) -> None:
        self.created_pages.append(page)

    async def create_new_chat(self, context: Any = None) -> Any:
        if self._chat_cursor < len(self.chats):
            page = self.chats[self._chat_cursor]
        else:
            page = FakePage()
        self._chat_cursor += 1
        self.created_pages.append(page)
        return page

    async def close_chat(self, page: Any) -> None:
        self.closed_pages.append(page)

    async def send_message(self, page: Any, text: str) -> None:
        self.sent.append((page, text))

    async def wait_for_response(self, page: Any, timeout_ms: int) -> str:
        self.waits.append(timeout_ms)
        value = self._next_response(self._response_cursor)
        self._response_cursor += 1
        if isinstance(value, Exception):
            raise value
        return value

    async def is_logged_in(self, page: Any) -> bool:
        return True


# ---------------------------------------------------------------------------
# Helpers for provider tests against seeded selectors
# ---------------------------------------------------------------------------


def fixture_selector_counts(**overrides: int) -> Dict[str, int]:
    """Element counts matching the SEEDED provider selectors.

    Mirrors ``contracts/summarizer-config.json``: the fixture chat page has
    a textarea, a submit button, one assistant message, no stop button, a
    new-chat link and a user avatar.
    """
    counts = {
        "textarea": 1,
        "[contenteditable='true']": 0,
        "button[type='submit']": 1,
        "button[aria-label*='Send']": 0,
        "[data-message-author-role='assistant']": 1,
        ".assistant-message": 0,
        "button[aria-label*='Stop']": 0,
        "a[href='/new']": 1,
        "button[aria-label*='New chat']": 0,
        ".user-avatar": 1,
        "[data-testid='profile']": 0,
    }
    counts.update(overrides)
    return counts


def primary_js_for(containers: List[str], stops: List[str]) -> str:
    """Rebuild the extractor's primary predicate (used to assert JS shape)."""
    from summarizer.extractor import _build_primary_check_js

    return _build_primary_check_js(containers, stops)


def json_embedded(value: str, js: str) -> bool:
    """Whether ``value`` appears JSON-quoted inside the generated JS."""
    return json.dumps(value) in js
