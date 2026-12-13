"""Page readiness — "is the chat UI actually there yet?".

Client-rendered chat sites (Duck.ai, ChatGPT, …) answer
``domcontentloaded`` long before React/Vue mounts the composer. Probing
selectors at that moment finds an empty ``#app`` and used to be read as
"logged out", which aborted a whole run with ``login_required`` on a site
that never needed an account.

This module answers one question with a bounded, polled wait:

* ``ready``           — a visible, enabled composer matched.
* ``login_required``  — a login affordance or login-wall text is visible.
* ``captcha_required``— a verification challenge is visible.
* ``access_blocked``  — an access-block wall is visible.
* ``not_ready``       — the deadline passed with none of the above.

The critical rule: **absence of a composer is never proof of a logout.**
``login_required`` requires positive evidence. A page that never renders is
a selector/network problem (``not_ready``), and callers map that onto
``selectors_stale`` with a message naming both hypotheses.

Everything is injectable (``clock``/``sleep``) so unit tests run instantly,
mirroring :func:`summarizer.extractor.poll_until_stable`.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Optional, Sequence

from summarizer.anomalies import first_matching_marker
from summarizer.regions import visible_text_excluding

# ---------------------------------------------------------------------------
# States (wire values where they overlap with HealthStatus)
# ---------------------------------------------------------------------------

READY = "ready"
LOGIN_REQUIRED = "login_required"
CAPTCHA = "captcha_required"
BLOCKED = "access_blocked"
NOT_READY = "not_ready"

#: How long a client-rendered page gets to mount its composer. Duck.ai was
#: measured at ~3.3 s on a cold profile; 20 s covers slow disks/networks
#: without making a genuinely broken selector wait for minutes.
DEFAULT_UI_READY_TIMEOUT_MS = 20_000
MIN_UI_READY_TIMEOUT_MS = 1_000
MAX_UI_READY_TIMEOUT_MS = 120_000

#: Poll cadence while waiting for the app to render.
UI_READY_POLL_MS = 250

#: Consecutive positive polls before declaring READY. A skeleton page can
#: briefly contain an input that is replaced during hydration.
UI_READY_CONFIRM_POLLS = 2

#: One reload is allowed when the deadline passes with no composer and no
#: wall (stale service-worker shell / transient bundle failure).
UI_READY_RELOAD_ON_TIMEOUT = True

#: Body-text markers (case-insensitive substrings) that mean a human step is
#: required. Intentionally specific: a model answer may *discuss* CAPTCHAs.
CAPTCHA_MARKERS: Sequence[str] = (
    "verify you are human",
    "confirm you are human",
    "prove you are human",
    "verify you are not a robot",
    "are you a robot",
    "complete the following challenge",
    "confirm this prompt was made by a human",
    "select all squares containing",
    "checking your browser",
    "enable javascript and cookies to continue",
)

ACCESS_BLOCKED_MARKERS: Sequence[str] = (
    "access denied",
    "you are blocked",
    "unusual activity",
    "temporarily unavailable due to suspicious",
    "rate limit exceeded",
)

LOGIN_MARKERS: Sequence[str] = (
    "log in to continue",
    "login to continue",
    "sign in to continue",
    "please log in",
    "please sign in",
)

#: JS probe: visible page text (never scripts/styles). Used for wall
#: detection so a bundle string cannot trip a marker.
_VISIBLE_TEXT_JS = "() => (document.body && document.body.innerText) || ''"

#: JS probe: a loader/skeleton still occupies the page (diagnostic only).
_SKELETON_JS = """() => {
  const sel = '[id*="loader"], [class*="loader"], [class*="skeleton"], ' +
              '[class*="spinner"], [aria-busy="true"]';
  try { return !!document.querySelector(sel); } catch (e) { return false; }
}"""

_READY_STATE_JS = "() => document.readyState"


@dataclass
class Readiness:
    """Outcome of :func:`wait_for_interactive`."""

    state: str
    elapsed_ms: int = 0
    ready_state: str = ""
    composer_matched: Optional[str] = None
    detail: Dict[str, Any] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        return self.state == READY

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "elapsed_ms": self.elapsed_ms,
            "ready_state": self.ready_state,
            "composer_matched": self.composer_matched,
            "detail": self.detail,
        }


def resolve_ready_timeout_ms(explicit: Optional[int] = None) -> int:
    """Timeout for the readiness wait (explicit > env > default), clamped.

    The env override exists for support/debugging slow machines; it is read
    once per call and never written to stdout.
    """
    # An explicit value is a caller decision (tests inject a tiny budget);
    # only the environment override is clamped defensively.
    if explicit is not None:
        return max(1, int(explicit))
    raw = os.environ.get("NOVEL_SUMMARY_UI_READY_TIMEOUT_MS")
    value: Optional[int] = None
    if raw:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = None
    if value is None:
        return DEFAULT_UI_READY_TIMEOUT_MS
    return max(MIN_UI_READY_TIMEOUT_MS, min(MAX_UI_READY_TIMEOUT_MS, int(value)))


def first_marker(text: str, markers: Sequence[str]) -> Optional[str]:
    """First case-insensitive WORD-BOUNDED marker found in ``text``.

    Round 1: substring matching became word-boundary matching (via
    ``summarizer.anomalies``) so "slowed downhill" can never match a
    "slow down" marker and chapter prose stays invisible to wall probes.
    """
    return first_matching_marker(text, markers)


async def _safe_evaluate(page: Any, js: str, arg: Any = None) -> Any:
    try:
        return await page.evaluate(js, arg) if arg is not None else await page.evaluate(js)
    except Exception:
        return None


async def visible_text(page: Any) -> Optional[str]:
    """Visible body text.

    ``None`` means the probe is unavailable (fakes, exotic embeddings) — the
    caller may fall back to raw HTML. An empty string means the page really
    has no visible text yet, which is "keep waiting", never "scan scripts".
    """
    text = await _safe_evaluate(page, _VISIBLE_TEXT_JS)
    return text if isinstance(text, str) else None


async def scan_text_for_wall(text: str) -> tuple[Optional[str], Optional[str]]:
    """``(state, marker)`` for a wall found in ``text``."""
    captcha = first_marker(text, CAPTCHA_MARKERS)
    if captcha:
        return CAPTCHA, captcha
    blocked = first_marker(text, ACCESS_BLOCKED_MARKERS)
    if blocked:
        return BLOCKED, blocked
    return None, None


async def detect_wall(
    page: Any, exclude_selectors: Sequence[str] = ()
) -> tuple[Optional[str], Optional[str]]:
    """Detect a CAPTCHA/block wall from VISIBLE page text.

    Visible text only: raw HTML includes the SPA bundle, and a bundle string
    containing "captcha" must never pause a run. A page that has not rendered
    yet has no visible text, which is exactly the "keep waiting" answer.

    ``exclude_selectors`` (message containers) scopes the scan OUTSIDE the
    conversation when given — Round 1: pasted novel text inside user/assistant
    turns can never trip a wall marker.
    """
    if exclude_selectors:
        text = await visible_text_excluding(page, exclude_selectors)
    else:
        text = await visible_text(page)
    if not text:
        return None, None
    return await scan_text_for_wall(text)


async def detect_login_wall(
    page: Any, exclude_selectors: Sequence[str] = ()
) -> Optional[str]:
    """Login-wall marker from visible text (positive evidence of a logout)."""
    if exclude_selectors:
        text = await visible_text_excluding(page, exclude_selectors)
    else:
        text = await visible_text(page)
    return first_marker(text or "", LOGIN_MARKERS)


async def _is_editable(page: Any, selector: str) -> bool:
    """False only when the matched composer is disabled/readonly.

    Unknown/unsupported probes count as editable: a fake page (tests) or an
    exotic embedding must not be forced into the not-ready path.
    """
    js = """(sel) => {
      const el = document.querySelector(sel);
      if (!el) return false;
      if (el.disabled || el.readOnly) return false;
      if (el.getAttribute && el.getAttribute('contenteditable') === 'false') return false;
      return true;
    }"""
    value = await _safe_evaluate(page, js, selector)
    return True if value is None else bool(value)


async def _document_ready_state(page: Any) -> str:
    value = await _safe_evaluate(page, _READY_STATE_JS)
    return value if isinstance(value, str) else ""


async def _skeleton_present(page: Any) -> bool:
    value = await _safe_evaluate(page, _SKELETON_JS)
    return bool(value)


async def wait_for_interactive(
    provider: Any,
    page: Any,
    *,
    timeout_ms: Optional[int] = None,
    poll_ms: Optional[int] = None,
    confirm_polls: int = UI_READY_CONFIRM_POLLS,
    reload_on_timeout: bool = UI_READY_RELOAD_ON_TIMEOUT,
    clock: Optional[Callable[[], float]] = None,
    sleep: Optional[Callable[[float], Awaitable[None]]] = None,
) -> Readiness:
    """Wait (bounded) until the chat UI is interactive or a wall appears.

    ``provider`` supplies ``_locate`` and ``looks_signed_out`` (the
    selector-driven :class:`GenericChatProvider`); any object with those two
    methods works, which is what the tests use.
    """
    clock = clock or time.monotonic
    timeout_ms = resolve_ready_timeout_ms(timeout_ms)
    poll_ms = UI_READY_POLL_MS if poll_ms is None else max(0, int(poll_ms))
    confirm_needed = max(1, int(confirm_polls))

    async def _sleep(seconds: float) -> None:
        if sleep is None:
            await asyncio.sleep(seconds)
        else:
            await sleep(seconds)

    first_started = clock()
    attempt_started = first_started
    reloaded = False
    confirm = 0
    composer: Optional[str] = None
    last_ready_state = ""
    last_skeleton = False

    def _wall_excludes() -> Sequence[str]:
        """Provider-declared message containers (Round 1 scoping hook)."""
        fn = getattr(provider, "_message_exclusion_selectors", None)
        if not callable(fn):
            return ()
        try:
            return fn() or ()
        except Exception:
            return ()

    while True:
        wall_state, wall_marker = await detect_wall(page, _wall_excludes())
        if wall_state is not None:
            return Readiness(
                state=wall_state,
                elapsed_ms=int((clock() - first_started) * 1000),
                ready_state=last_ready_state,
                detail={"marker": wall_marker, "url": getattr(page, "url", None)},
            )

        match = await provider._locate(page, "input", prefer_visible=True)  # noqa: SLF001
        composer_visible = bool(match.matched and match.visible)
        editable = False
        if composer_visible:
            editable = await _is_editable(page, match.matched)

        if composer_visible and editable:
            confirm += 1
            composer = match.matched
            if confirm >= confirm_needed:
                return Readiness(
                    state=READY,
                    elapsed_ms=int((clock() - first_started) * 1000),
                    ready_state=last_ready_state,
                    composer_matched=composer,
                    detail={"skeleton": last_skeleton},
                )
        else:
            # A visible-but-disabled composer is not usable; fall through so a
            # login affordance next to it can still classify the page.
            confirm = 0
            composer = None
            try:
                signed_out = bool(await provider.looks_signed_out(page))
            except Exception:
                signed_out = False
            login_marker = await detect_login_wall(page, _wall_excludes())
            if signed_out or login_marker:
                return Readiness(
                    state=LOGIN_REQUIRED,
                    elapsed_ms=int((clock() - first_started) * 1000),
                    ready_state=last_ready_state,
                    detail={
                        "reason": "login_affordance" if signed_out else "login_wall_text",
                        "marker": login_marker,
                    },
                )

        if clock() - attempt_started >= timeout_ms / 1000.0:
            if reload_on_timeout and not reloaded:
                reloaded = True
                attempt_started = clock()
                confirm = 0
                try:
                    reload = getattr(page, "reload", None)
                    if callable(reload):
                        await reload(timeout=timeout_ms, wait_until="domcontentloaded")
                except Exception:
                    pass
                await _sleep(poll_ms / 1000.0)
                continue
            text = await visible_text(page)
            return Readiness(
                state=NOT_READY,
                elapsed_ms=int((clock() - first_started) * 1000),
                ready_state=last_ready_state,
                detail={
                    "reason": "composer_not_found",
                    "timeout_ms": timeout_ms,
                    "reloaded": reloaded,
                    "skeleton": last_skeleton,
                    "body_text_chars": len(text),
                    "composer_tried": list(getattr(match, "alternatives", []) or []),
                    "url": getattr(page, "url", None),
                },
            )

        last_ready_state = await _document_ready_state(page)
        last_skeleton = await _skeleton_present(page)
        await _sleep(poll_ms / 1000.0)


def readiness_message(readiness: Readiness, *, subject: str = "the page") -> str:
    """One human sentence for a non-ready verdict (health/doctor messages)."""
    seconds = max(1, readiness.elapsed_ms // 1000)
    if readiness.state == LOGIN_REQUIRED:
        marker = readiness.detail.get("marker")
        suffix = f" (matched: {marker!r})" if marker else ""
        return f"{subject} is showing a login wall{suffix} — sign in inside the browser window"
    if readiness.state == CAPTCHA:
        return (
            f"{subject} is showing a verification challenge — solve it inside "
            "the browser window, then retry"
        )
    if readiness.state == BLOCKED:
        return f"{subject} is blocking automation — clear the block inside the browser window"
    return (
        f"{subject} never finished loading: no composer matched after {seconds}s "
        "(the site may still be loading, or its input selector changed — this "
        "is not a sign-in problem)"
    )
