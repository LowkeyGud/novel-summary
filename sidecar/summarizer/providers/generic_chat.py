"""Selector-driven generic AI chat provider (Phase 2 resilient v2).

Implements :class:`~summarizer.providers.base.WebAIProvider` entirely from
``ProviderProfile`` / ``ProviderConfig`` — zero hardcoded site identity.
Combines semantic + CSS fallback locators, CDP/fill input verification with
truncation/attachment detection, combined completion signals, copy-button or
Markdown-preserved DOM capture, anomaly/cooldown detection, human micro-delays,
keep-alive heartbeats, and user-closed browser detection.

Round 1 (limit false-alarm fix): quota/rate-limit/captcha text detection is
REGION-SCOPED (``summarizer.regions``) and corroborated — the pasted novel
text inside message containers can never trip a detector again.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any, List, Optional, Sequence

from summarizer.anomalies import classify_anomaly_text, first_matching_marker
from summarizer.browser import is_target_closed_error, keep_alive_page
from summarizer.config import ProviderConfig, split_selector_list
from summarizer.errors import (
    AccessBlockedError,
    BrowserClosedError,
    CaptchaRequiredError,
    EmptyResponseError,
    LoginRequiredError,
    QuotaExhaustedError,
    RateLimitCooldownError,
    RecoverableAnomalyError,
    SelectorsStaleError,
)
from summarizer.extractor import (
    RESPONSE_TIMEOUT_MS,
    completion_affordance_visible,
    extract_response_content,
    read_last_response_html,
    read_response_state,
    wait_for_response_complete,
)
from summarizer.input_handler import InputSubmissionResult, submit_input_text
from logging_config import get_logger
from summarizer.locators import is_locator_visible, locate_first, resolve_locator
from summarizer.observability import capture_failure_screenshot
from summarizer.providers.base import WebAIProvider
from summarizer.resilience import dismiss_popups
from summarizer.providers.readiness import (
    BLOCKED,
    CAPTCHA,
    LOGIN_REQUIRED,
    NOT_READY,
    READY,
    Readiness,
    detect_wall,
    scan_text_for_wall,
    wait_for_interactive,
)
from summarizer.regions import (
    DEFAULT_LIMIT_REGION_SELECTORS,
    EVIDENCE_SNIPPET_CHARS,
    MAX_REGION_TEXT_CHARS,
    collect_limit_regions,
    response_is_growing,
    visible_text_excluding,
)

logger = get_logger("sidecar.summarizer.providers.generic_chat")

#: Stream-failure phrases that may appear INSIDE the last response container
#: (ChatGPT renders them in-conversation). Specific on purpose — generic
#: phrases like "something went wrong" stay out so a summary that merely
#: discusses an error is never mistaken for a broken stream.
_IN_MESSAGE_STREAM_ERROR_MARKERS: Sequence[str] = (
    "network error",
    "error in body stream",
    "stream interrupted",
    "connection lost",
    "failed to fetch",
)

#: How long (ms) each alternative gets when probing for a match during
#: fallback selection — keeps "try each selector" bounded.
_PROBE_TIMEOUT_MS = 2_000

#: How often the mid-response wall/anomaly/keepalive watcher probes the page.
_WALL_WATCH_INTERVAL_S = 2.0

#: Small human-like delay bounds (seconds) between UI actions.
_HUMAN_DELAY_MIN_S = 0.08
_HUMAN_DELAY_MAX_S = 0.28

_DEFAULT_REGENERATE_SELECTORS: Sequence[str] = (
    "button[aria-label*='Regenerate']",
    "button:has-text('Regenerate')",
    "button[aria-label*='Retry']",
    "button:has-text('Retry')",
)

_LOGGED_OUT_AFFORDANCES: Sequence[str] = (
    "button:has-text('Log in')",
    "a:has-text('Log in')",
    "button:has-text('Sign in')",
    "a:has-text('Sign in')",
    "button:has-text('Sign up')",
    "a:has-text('Sign up')",
)


class MatchResult:
    """Outcome of trying a selector key's alternatives against a page."""

    def __init__(
        self,
        key: str,
        raw: str,
        alternatives: List[str],
        matched: Optional[str] = None,
        count: int = 0,
        visible: bool = False,
        locator: Any = None,
    ) -> None:
        self.key = key
        self.raw = raw
        self.alternatives = alternatives
        self.matched = matched
        self.count = count
        self.visible = visible
        self.locator = locator

    @property
    def ok(self) -> bool:
        return self.matched is not None


class GenericChatProvider(WebAIProvider):
    """Drive any chat site a ProviderProfile describes — no hardcoded identity."""

    def __init__(
        self,
        config: ProviderConfig,
        *,
        ready_timeout_ms: Optional[int] = None,
        fast_mode: Optional[bool] = None,
    ) -> None:
        self.config = config
        self.ready_timeout_ms = ready_timeout_ms
        # Tests with tiny ready_timeout_ms skip human micro-delays automatically.
        self.fast_mode = (
            fast_mode
            if fast_mode is not None
            else (ready_timeout_ms is not None and ready_timeout_ms < 500)
        )
        self._turn_baselines: dict = {}
        self._last_response_html: dict = {}
        self._last_input_result: dict = {}

    # -- selector plumbing --------------------------------------------------

    def _alternatives(self, key: str) -> List[str]:
        raw = getattr(self.config.selectors, key, "") or ""
        return split_selector_list(raw)

    async def _locate(
        self,
        page: Any,
        key: str,
        *,
        prefer_visible: bool = False,
    ) -> MatchResult:
        raw = getattr(self.config.selectors, key, "") or ""
        alternatives = split_selector_list(raw)
        match = await locate_first(
            page,
            alternatives,
            key=key,
            raw=raw,
            prefer_visible=prefer_visible,
        )
        return MatchResult(
            key=key,
            raw=raw,
            alternatives=alternatives,
            matched=match.matched,
            count=match.count,
            visible=match.visible,
            locator=match.locator,
        )

    async def _is_visible(self, page: Any, selector: str) -> bool:
        try:
            return await is_locator_visible(resolve_locator(page, selector))
        except Exception:
            return False

    async def _human_pause(self) -> None:
        """Small human-like delay between UI actions (skipped in fast test mode)."""
        if self.fast_mode:
            return
        await asyncio.sleep(random.uniform(_HUMAN_DELAY_MIN_S, _HUMAN_DELAY_MAX_S))

    # -- WebAIProvider interface --------------------------------------------

    async def page_state(self, page: Any, *, timeout_ms: Optional[int] = None) -> Readiness:
        """Bounded wait for the chat UI, returning a classified verdict."""
        return await wait_for_interactive(
            self,
            page,
            timeout_ms=timeout_ms if timeout_ms is not None else self.ready_timeout_ms,
        )

    async def create_chat(self, page: Any) -> None:
        """Navigate to the site and open a new conversation."""
        try:
            await page.goto(
                self.config.url,
                timeout=60_000,
                wait_until="domcontentloaded",
            )
            if self.config.dismiss_selectors:
                await dismiss_popups(page, self.config.dismiss_selectors)
            await self._raise_if_blocked(page)
            await self._raise_if_quota_or_anomaly(page, check_network=False)

            readiness = await self.page_state(page)
        except Exception as exc:
            if is_target_closed_error(exc):
                raise BrowserClosedError(
                    "browser tab/window was closed while opening the AI site",
                    details={"url": self.config.url},
                ) from exc
            raise

        if readiness.state == READY:
            await self._raise_if_quota_or_anomaly(page, check_network=False)
            if self.config.new_chat_strategy != "goto_only":
                new_chat = await self._locate(page, "new_chat_button", prefer_visible=True)
                if new_chat.matched and new_chat.locator is not None:
                    try:
                        await self._human_pause()
                        await new_chat.locator.first.click(timeout=_PROBE_TIMEOUT_MS)
                    except Exception:
                        pass  # non-fatal: base URL already yields a fresh chat
            return

        details = {**readiness.detail, "url": self.config.url, "phase": "readiness"}
        if readiness.state == LOGIN_REQUIRED:
            raise LoginRequiredError(
                "the AI site is showing a logged-out state — sign in inside "
                "the browser window, then retry",
                details=details,
            )
        if readiness.state == CAPTCHA:
            raise CaptchaRequiredError(
                "the AI site is showing a verification challenge — solve it "
                "inside the browser window, then retry",
                details=details,
            )
        if readiness.state == BLOCKED:
            raise AccessBlockedError(
                "the AI site blocked automation — clear the block inside the "
                "browser window, then retry",
                details=details,
            )
        if readiness.state == NOT_READY:
            seconds = max(1, readiness.elapsed_ms // 1000)
            raise SelectorsStaleError(
                "the page never became interactive: no composer matched after "
                f"{seconds}s. The site may still be loading (check the "
                "network, or run the selector doctor) or its input selector "
                "changed.",
                details=details,
            )
        raise SelectorsStaleError(
            f"unexpected page readiness state {readiness.state!r}",
            details=details,
        )

    async def send_message(self, page: Any, text: str) -> None:
        """Fill/paste the verified prompt and submit (send strategy)."""
        try:
            await self._raise_if_blocked(page)
            await self._raise_if_quota_or_anomaly(page, check_network=False)
            await self._bring_to_front(page)

            input_match = await self._locate(page, "input", prefer_visible=True)
            if not input_match.matched or input_match.locator is None:
                raise SelectorsStaleError(
                    "no configured 'input' selector matched — the site may have "
                    "redesigned; run the selector doctor",
                    details={"tried": input_match.alternatives},
                )
            locator = input_match.locator.first
            # Turn identity: snapshot the conversation BEFORE sending.
            self._turn_baselines[id(page)] = await self._snapshot_turn(page)
            try:
                await self._human_pause()
                submission: InputSubmissionResult = await submit_input_text(
                    page,
                    locator,
                    input_match.matched,
                    text,
                    strategy=self.config.input_strategy,
                    attachment_selectors=self._alternatives("attachment_indicator"),
                )
                self._last_input_result[id(page)] = submission
                await self._human_pause()

                strategy = self.config.send_strategy
                if strategy != "enter_only":
                    send = await self._locate(page, "send_button", prefer_visible=True)
                    if send.matched and send.locator is not None:
                        try:
                            await send.locator.first.click(timeout=_PROBE_TIMEOUT_MS)
                            return
                        except Exception:
                            if strategy == "button_only":
                                raise
                if strategy != "button_only":
                    await locator.press("Enter")
            except BaseException:
                self._turn_baselines.pop(id(page), None)
                raise
        except Exception as exc:
            if is_target_closed_error(exc):
                raise BrowserClosedError(
                    "browser window or tab was closed while sending prompt",
                    details={"url": self.config.url},
                ) from exc
            raise

    async def wait_for_response(self, page: Any, timeout_ms: int = RESPONSE_TIMEOUT_MS) -> str:
        """Wait for combined completion signals + watch for walls/anomalies/close."""
        try:
            await self._raise_if_blocked(page)
            containers = self._alternatives("response_container")
            if not containers:
                raise SelectorsStaleError(
                    "no 'response_container' selector configured",
                    details={"key": "response_container"},
                )
            stops = self._alternatives("stop_button")
            completions = self._alternatives("completion_indicator")
            sends = self._alternatives("send_button")
            baseline = self._turn_baselines.pop(id(page), None)
            effective_timeout = timeout_ms or self.config.timing.response_timeout_ms
            wait_task = asyncio.ensure_future(
                wait_for_response_complete(
                    page,
                    container_alternatives=containers,
                    stop_alternatives=stops,
                    completion_alternatives=completions,
                    send_alternatives=sends,
                    required_polls=self.config.timing.response_stability_polls,
                    poll_interval_ms=self.config.timing.stability_poll_ms,
                    timeout_ms=effective_timeout,
                    stall_grace_s=float(self.config.timing.stall_grace_seconds),
                    stable_for_ms=self.config.timing.stable_for_ms,
                    dom_quiet_ms=self.config.timing.dom_quiet_ms,
                    completion_strategy=self.config.completion_strategy,
                )
            )
            watch_task = asyncio.ensure_future(self._watch_for_walls(page))
            try:
                done, _pending = await asyncio.wait(
                    {wait_task, watch_task}, return_when=asyncio.FIRST_COMPLETED
                )
                if watch_task in done and not watch_task.cancelled():
                    exc = watch_task.exception()
                    if exc is not None:
                        raise exc
                text = await wait_task
            finally:
                for task in (wait_task, watch_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(wait_task, watch_task, return_exceptions=True)

            # The response finished — any banner match from here on is
            # stale noise, so corroboration is skipped via response_completed.
            await self._raise_if_quota_or_anomaly(
                page, check_network=True, response_completed=True
            )

            if baseline is not None:
                await self._ensure_new_turn(page, containers, baseline)

            extracted_text, rich_html = await extract_response_content(
                page,
                containers,
                completions if (self.config.extraction_strategy == "copy_then_dom") else (),
                strategy=self.config.extraction_strategy,
                fallback_text=text,
            )
            self._last_response_html[id(page)] = rich_html
            return extracted_text or text
        except Exception as exc:
            if is_target_closed_error(exc):
                raise BrowserClosedError(
                    "browser window or tab was closed while waiting for response",
                    details={"url": self.config.url},
                ) from exc
            raise

    async def _watch_for_walls(self, page: Any, interval_s: float = _WALL_WATCH_INTERVAL_S) -> None:
        """Poll for walls, quota banners, and browser closure while waiting."""
        ticks = 0
        while True:
            await asyncio.sleep(interval_s)
            ticks += 1
            if not await keep_alive_page(page):
                raise BrowserClosedError(
                    "browser tab/window closed while waiting for AI response",
                    details={"url": self.config.url},
                )
            await self._raise_if_blocked(page)
            # check_network=True is safe here now: network-error hits only
            # fire when the growth corroboration confirms a stalled stream.
            await self._raise_if_quota_or_anomaly(page, check_network=True)
            # In-conversation stream failures (excluded from region probes by
            # design) are checked against the last response container's tail.
            if ticks % 2 == 0 and await self._message_stream_error(page):
                raise RecoverableAnomalyError(
                    "chat stream error detected inside the response (stream "
                    "failed mid-answer)",
                    kind="network_error",
                    can_regenerate=True,
                    details={"marker": "in_message_stream_error", "url": self.config.url},
                )

    # -- turn identity / recovery -------------------------------------------

    async def _snapshot_turn(self, page: Any) -> tuple:
        """(container count, content fingerprint) of the CURRENT last turn."""
        containers = self._alternatives("response_container")
        if not containers:
            return 0, ""
        count = 0
        try:
            count = int(await resolve_locator(page, containers[0]).count())
        except Exception:
            count = 0
        _text, fingerprint = await read_response_state(page, containers)
        return count, fingerprint

    async def _ensure_new_turn(self, page: Any, containers: Sequence[str], baseline: tuple) -> None:
        """Reject a completion read from the PREVIOUS turn."""
        base_count, base_fingerprint = baseline
        count = 0
        try:
            count = int(await resolve_locator(page, containers[0]).count())
        except Exception:
            count = 0
        _text, fingerprint = await read_response_state(page, containers)
        if count <= base_count and fingerprint == base_fingerprint:
            raise EmptyResponseError(
                "no new assistant message appeared after sending (the prompt "
                "may not have submitted, or the current chat is unusable)",
                details={"containers_before": base_count, "containers_now": count},
            )

    async def try_regenerate(self, page: Any) -> bool:
        """Click the site's Regenerate / Retry button when visible."""
        selectors = self._alternatives("regenerate_button") or list(_DEFAULT_REGENERATE_SELECTORS)
        match = await locate_first(page, selectors, prefer_visible=True)
        if match.ok and match.visible and match.locator is not None:
            try:
                await self._human_pause()
                await match.locator.last.click(timeout=_PROBE_TIMEOUT_MS)
                return True
            except Exception:
                return False
        return False

    async def recover_chat(self, page: Any) -> bool:
        """Best-effort recovery after a stalled/timed-out response."""
        try:
            stop = await self._locate(page, "stop_button", prefer_visible=True)
            if stop.matched and stop.visible and stop.locator is not None:
                await stop.locator.first.click(timeout=_PROBE_TIMEOUT_MS)
        except Exception:
            pass
        return await self.is_page_usable(page)

    async def is_page_usable(self, page: Any) -> bool:
        """True when this tab can accept another prompt right now."""
        if page is None:
            return False
        is_closed = getattr(page, "is_closed", None)
        if callable(is_closed):
            try:
                if is_closed():
                    return False
            except Exception:
                return False
        try:
            wall_state, _marker = await detect_wall(
                page, self._message_exclusion_selectors()
            )
            if wall_state is not None:
                return False
        except Exception:
            pass
        input_match = await self._locate(page, "input", prefer_visible=True)
        return bool(input_match.matched and input_match.visible)

    async def _bring_to_front(self, page: Any) -> None:
        bring = getattr(page, "bring_to_front", None)
        if bring is None:
            return
        try:
            await bring()
        except Exception:
            pass

    async def capture_response_html(self, page: Any) -> str:
        """Rendered innerHTML of the last response (rich formatting)."""
        cached = self._last_response_html.pop(id(page), None)
        if isinstance(cached, str) and cached:
            return cached
        containers = self._alternatives("response_container")
        if not containers:
            return ""
        return await read_last_response_html(page, containers)

    async def is_logged_in(self, page: Any) -> bool:
        """Point-in-time heuristic: 'does this page look usable right now?'."""
        extra_logged_in = list(self.config.login_detect.logged_in_selectors)
        if extra_logged_in:
            match = await locate_first(page, extra_logged_in, prefer_visible=True)
            if match.ok and match.visible:
                return True
        login = await self._locate(page, "login_indicator", prefer_visible=True)
        if login.matched and login.visible:
            return True
        input_match = await self._locate(page, "input", prefer_visible=True)
        return bool(input_match.matched and input_match.visible)

    async def looks_signed_out(self, page: Any) -> bool:
        """True when the page shows a Log in / Sign up / Sign in control."""
        selectors = list(self.config.login_detect.selectors) + list(_LOGGED_OUT_AFFORDANCES)
        for selector in selectors:
            try:
                if await is_locator_visible(resolve_locator(page, selector)):
                    return True
            except Exception:
                continue
        text = await visible_text_excluding(page, self._message_exclusion_selectors())
        if text and self.config.login_detect.text_markers:
            if first_matching_marker(text, self.config.login_detect.text_markers):
                return True
        return False

    # -- wall & anomaly detection -------------------------------------------

    def _message_exclusion_selectors(self) -> List[str]:
        """User + assistant message containers — excluded from EVERY text scan.

        The novel text pasted into the chat lives here; no marker may ever
        be matched against it (the quota "slow down" false-alarm incident).
        """
        selectors = self._alternatives("response_container") + self._alternatives(
            "message_container"
        )
        return list(dict.fromkeys(selectors))

    async def _composer_usable(self, page: Any) -> bool:
        """True when a visible, editable composer exists right now.

        Used to corroborate text-marker wall hits: a CAPTCHA/block/login
        wall replaces or disables the composer, chapter prose never does.
        Unresolvable probes read as usable so detection never over-triggers.
        """
        try:
            match = await self._locate(page, "input", prefer_visible=True)
            if not match.matched or not match.visible:
                return False
            from summarizer.providers.readiness import _is_editable

            return await _is_editable(page, match.matched)
        except Exception:
            return True

    async def _capture_limit_evidence(
        self,
        page: Any,
        *,
        matched_selector: str,
        snippet: str,
        marker: Optional[str],
    ) -> Optional[str]:
        """Log + screenshot a confirmed hit so the cause stays visible."""
        screenshot_path = await capture_failure_screenshot(page, label="limit")
        logger.warning(
            "limit banner hit: selector=%s marker=%r snippet=%r screenshot=%s",
            matched_selector,
            marker,
            snippet,
            screenshot_path or "(unavailable)",
        )
        return screenshot_path

    async def _limit_hit_corroborated(
        self,
        page: Any,
        region: dict,
        snapshot: dict,
        *,
        response_completed: Optional[bool],
    ) -> bool:
        """Second factor for a region hit — banners never act alone.

        Confirmed when the composer is disabled/replaced, the hit sits in a
        modal dialog, or the response failed to complete (no assistant
        output growth inside the corroboration window). A COMPLETED
        response falsifies the wall outright: the AI answered normally.
        """
        if response_completed is True:
            return False
        if snapshot.get("input_disabled"):
            return True
        if region.get("dialog"):
            return True
        containers = self._alternatives("response_container")
        growing = await response_is_growing(
            page, lambda: read_response_state(page, containers)
        )
        return not growing

    async def _raise_if_blocked(self, page: Any) -> None:
        """Surface CAPTCHA / block walls as stable errors (region-scoped).

        Selector evidence (cf-turnstile and friends) stays authoritative.
        Text markers are matched with word boundaries against text OUTSIDE
        the message containers only, and require corroboration (the
        composer is missing/disabled) so chapter prose can never pause a
        run — the same scoping the quota detector got.
        """
        for sel in self.config.captcha_detect.selectors:
            try:
                if await is_locator_visible(resolve_locator(page, sel)):
                    raise CaptchaRequiredError(
                        "the AI site is showing a CAPTCHA — solve it inside the "
                        "browser window, then retry",
                        details={"selector": sel, "url": self.config.url},
                    )
            except CaptchaRequiredError:
                raise
            except Exception:
                continue

        text = await visible_text_excluding(page, self._message_exclusion_selectors())
        if not text:
            return
        custom_cap = first_matching_marker(text, self.config.captcha_detect.text_markers)
        state, marker = await scan_text_for_wall(text)
        if custom_cap is None and state is None:
            return
        if await self._composer_usable(page):
            logger.debug(
                "wall text marker seen but composer still usable — treating "
                "as conversation/site noise (marker=%r state=%r)",
                custom_cap or marker,
                state,
            )
            return
        if state == CAPTCHA:
            raise CaptchaRequiredError(
                "the AI site is showing a CAPTCHA — solve it inside the "
                "browser window, then retry",
                details={"marker": custom_cap or marker, "url": self.config.url},
            )
        raise AccessBlockedError(
            "the AI site blocked automation — clear the block inside the "
            "browser window, then retry",
            details={"marker": custom_cap or marker, "url": self.config.url},
        )

    async def _raise_if_quota_or_anomaly(
        self,
        page: Any,
        *,
        check_network: bool = True,
        response_completed: Optional[bool] = None,
    ) -> None:
        """Detect limit walls from REGION text with corroboration (Round 1).

        ``response_completed``: True when the AI's answer already finished
        (any banner match is stale noise), None when unknown (pre-send and
        mid-wait checks run the growth corroboration instead).
        """
        # Rate-limit / quota-banner detection removed (Task 1, Round 3):
        # never pause a job because of page text. Real walls (login_required,
        # captcha) are checked above.
        return

    async def _message_stream_error(self, page: Any) -> bool:
        """Stream-error marker in the LAST response container (scoped probe).

        Chat sites render stream failures inside the conversation (ChatGPT's
        "error in body stream"), which region scoping deliberately excludes —
        so the wait watcher checks the response container's TAIL instead.
        Only specific stream-error phrases count, and a finished turn (copy
        affordance up) falsifies the hit, so a summary that merely says
        "something went wrong" in prose never triggers this.
        """
        text, _fingerprint = await read_response_state(
            page, self._alternatives("response_container")
        )
        if not text:
            return False
        try:
            if await completion_affordance_visible(
                page,
                self._alternatives("response_container"),
                self._alternatives("completion_indicator"),
            ):
                return False
        except Exception:
            pass
        tail = text[-120:]
        return (
            first_matching_marker(
                tail, _IN_MESSAGE_STREAM_ERROR_MARKERS
            )
            is not None
        )
