"""Provider health check (B1).

Answers the Settings UI's "Test Connection" question with one structured
verdict:

* ``ready``           — page reachable, composer mounted, required selectors match.
* ``login_required``  — a login wall / challenge is actually visible.
* ``selectors_stale`` — reachable, but a required selector never matched
  (including "the SPA never finished loading" — NOT a sign-in problem).
* ``unreachable``     — the page never loaded (network, DNS, bad URL).

Checks are informational for optional keys (stop button, new-chat button,
login indicator) and REQUIRED for ``input`` + ``response_container``.

Readiness first (B4): a client-rendered site answers ``domcontentloaded``
before its composer exists. Probing immediately used to report Duck.ai as
logged out. The page now gets a bounded wait; only positive evidence (a
visible login affordance or login-wall text) produces ``login_required``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, List, Optional

from summarizer.browser import browser_manager
from summarizer.config import ProviderConfig, load_provider_config
from summarizer.errors import (
    ErrorCode,
    FATAL_ERRORS,
    SummarizerError,
)
from summarizer.providers.generic_chat import GenericChatProvider
from summarizer.providers.readiness import (
    BLOCKED,
    CAPTCHA,
    LOGIN_REQUIRED,
    NOT_READY,
    READY,
)
from summarizer.providers.selector_checks import SelectorCheckResult, check_all_selectors

#: Required selector keys for a runnable site.
REQUIRED_SELECTOR_KEYS = ("input", "response_container")

#: Appended to ready verdicts when the page is usable but not signed in —
#: guest-capable sites (ChatGPT, Duck.ai) show Log in buttons while anonymous
#: chat works, so being signed out is informational, not a failure.
GUEST_MODE_NOTE = (
    " Guest mode: the site is not signed in — anonymous chat is being used, "
    "which is fine while it works. If replies start failing or hitting usage "
    "walls, sign in inside the browser window."
)

GOTO_TIMEOUT_MS = 30_000


class HealthStatus:
    """String constants (wire values) for the health verdict."""

    READY = "ready"
    LOGIN_REQUIRED = "login_required"
    SELECTORS_STALE = "selectors_stale"
    UNREACHABLE = "unreachable"
    ERROR = "error"


@dataclass
class ProviderHealth:
    """Structured result of :func:`check_provider_health`."""

    status: str
    provider_name: str
    url: str
    message: str = ""
    logged_in: Optional[bool] = None
    checks: List[SelectorCheckResult] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.status == HealthStatus.READY

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "provider_name": self.provider_name,
            "url": self.url,
            "message": self.message,
            "logged_in": self.logged_in,
            "checks": [c.model_dump() for c in self.checks],
        }


async def check_provider_health(
    config: Optional[ProviderConfig] = None,
    repo: Any = None,
    *,
    context_factory: Optional[Any] = None,
    ready_timeout_ms: Optional[int] = None,
) -> ProviderHealth:
    """Probe the configured AI site and classify its readiness.

    ``context_factory`` — optional async callable returning a browser
    context (tests inject a fake serving the fixture chat page). Without
    one, the shared :data:`~summarizer.browser.browser_manager` session is
    used (launching the system Edge/Chrome if needed).

    ``ready_timeout_ms`` — override the page-readiness budget (tests use a
    tiny value; production leaves it unset).
    """
    config = config or load_provider_config(repo)
    provider = GenericChatProvider(config, ready_timeout_ms=ready_timeout_ms)
    page = None
    try:
        if context_factory is not None:
            context = await context_factory()
        else:
            session = await browser_manager.get_session()
            context = session.context
        page = await context.new_page()
    except FATAL_ERRORS:
        raise
    except Exception as exc:
        return ProviderHealth(
            status=HealthStatus.UNREACHABLE,
            provider_name=config.name,
            url=config.url,
            message=f"could not open a browser page: {exc}",
        )

    try:
        try:
            await page.goto(config.url, timeout=GOTO_TIMEOUT_MS, wait_until="domcontentloaded")
        except Exception as exc:
            return ProviderHealth(
                status=HealthStatus.UNREACHABLE,
                provider_name=config.name,
                url=config.url,
                message=f"page did not load within {GOTO_TIMEOUT_MS // 1000}s: {exc}",
            )

        readiness = await provider.page_state(page)
        checks = await check_all_selectors(provider, page)

        if readiness.state in (LOGIN_REQUIRED, CAPTCHA, BLOCKED):
            message = _human_step_message(readiness.state, readiness)
            return ProviderHealth(
                status=HealthStatus.LOGIN_REQUIRED,
                provider_name=config.name,
                url=config.url,
                message=message,
                logged_in=False,
                checks=checks,
            )

        if readiness.state == NOT_READY:
            seconds = max(1, readiness.elapsed_ms // 1000)
            return ProviderHealth(
                status=HealthStatus.SELECTORS_STALE,
                provider_name=config.name,
                url=config.url,
                message=(
                    f"the page never finished loading: no composer matched after "
                    f"{seconds}s. This is not a sign-in problem. Either the site "
                    "is still loading / unreachable from this profile, or the "
                    "'input' selector changed — run the selector doctor and "
                    "compare its screenshot with a normal browser."
                ),
                # Unknown, NOT "signed out": the page never rendered.
                logged_in=None,
                checks=checks,
            )

        logged_in = await provider.is_logged_in(page)
        signed_out = await provider.looks_signed_out(page)

        missing = [
            c.key for c in checks if c.key in REQUIRED_SELECTOR_KEYS and not c.ok
        ]
        if missing:
            if missing == ["response_container"]:
                # Interactive page with no assistant reply in the DOM — normal
                # on an empty chat (this check never sends a message). The
                # extractor verifies the key at run time, once a reply exists.
                message = (
                    "provider ready: reachable and signed in, input matched. "
                    "response_container could not be verified because the "
                    "page shows no assistant reply yet (empty chat) — it is "
                    "verified during the run after the first reply arrives"
                )
                if signed_out:
                    message += GUEST_MODE_NOTE
                return ProviderHealth(
                    status=HealthStatus.READY,
                    provider_name=config.name,
                    url=config.url,
                    message=message,
                    logged_in=not signed_out,
                    checks=checks,
                )
            return ProviderHealth(
                status=HealthStatus.SELECTORS_STALE,
                provider_name=config.name,
                url=config.url,
                message=(
                    f"required selector(s) {', '.join(missing)} match nothing — "
                    "the site may have redesigned; run the selector doctor"
                ),
                logged_in=not signed_out,
                checks=checks,
            )

        message = "provider ready: reachable, signed in, required selectors match"
        if signed_out:
            message = "provider ready: reachable, required selectors match." + GUEST_MODE_NOTE
        return ProviderHealth(
            status=HealthStatus.READY,
            provider_name=config.name,
            url=config.url,
            message=message,
            logged_in=not signed_out,
            checks=checks,
        )
    finally:
        if page is not None:
            try:
                await page.close()
            except Exception:
                pass


def _human_step_message(state: str, readiness: Any) -> str:
    """One sentence for a login / challenge / block verdict."""
    if state == CAPTCHA:
        return (
            "the site is showing a verification challenge — solve it inside "
            "the browser window, then retry"
        )
    if state == BLOCKED:
        return (
            "the site is blocking automation — clear the block inside the "
            "browser window, then retry"
        )
    marker = (getattr(readiness, "detail", {}) or {}).get("marker")
    suffix = f" (matched: {marker!r})" if marker else ""
    return (
        "the site is reachable but showing a login wall"
        f"{suffix} — sign in inside the browser window"
    )


def check_provider_health_sync(
    config: Optional[ProviderConfig] = None,
    repo: Any = None,
    *,
    ready_timeout_ms: Optional[int] = None,
) -> dict:
    """Blocking wrapper for API routes (worker thread → fresh event loop)."""
    return asyncio.run(
        check_provider_health(
            config=config,
            repo=repo,
            ready_timeout_ms=ready_timeout_ms,
        )
    ).to_dict()


def status_from_error(error: SummarizerError) -> str:
    """Map a stable error code onto a health status (UI convenience)."""
    return {
        ErrorCode.LOGIN_REQUIRED: HealthStatus.LOGIN_REQUIRED,
        ErrorCode.SELECTORS_STALE: HealthStatus.SELECTORS_STALE,
        ErrorCode.CAPTCHA_REQUIRED: HealthStatus.LOGIN_REQUIRED,  # human step
        ErrorCode.ACCESS_BLOCKED: HealthStatus.UNREACHABLE,
        ErrorCode.BROWSER_UNAVAILABLE: HealthStatus.UNREACHABLE,
    }.get(error.code, HealthStatus.ERROR)
