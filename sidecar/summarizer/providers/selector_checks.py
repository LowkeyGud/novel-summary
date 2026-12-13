"""Selector verification shared by the health check and the doctor (B1).

Builds ``SelectorCheckResult`` models (defined additively in
``contracts/entities.py``) by probing every configured alternative of every
selector key against a live page.
"""

from __future__ import annotations

from typing import Any, List

from contracts.entities import SelectorAlternative, SelectorCheckResult

from summarizer.locators import resolve_locator
from summarizer.providers.generic_chat import GenericChatProvider

#: Selector keys probed, in report order.
SELECTOR_KEYS = (
    "input",
    "send_button",
    "response_container",
    "stop_button",
    "completion_indicator",
    "new_chat_button",
    "login_indicator",
)


async def _count_matches(page: Any, selector: str) -> int:
    try:
        return int(await resolve_locator(page, selector).count())
    except Exception:
        return 0


async def check_all_selectors(provider: GenericChatProvider, page: Any) -> List[SelectorCheckResult]:
    """Probe every selector key and return structured per-alternative results.

    The first matching alternative (provider's fallback order) is reported
    as ``matched_selector``; ``visible`` reflects that match.
    """
    results: List[SelectorCheckResult] = []
    for key in SELECTOR_KEYS:
        raw = getattr(provider.config.selectors, key)
        alternatives: List[SelectorAlternative] = []
        for alternative in provider._alternatives(key):  # noqa: SLF001 — same package
            alternatives.append(
                SelectorAlternative(
                    selector=alternative,
                    match_count=await _count_matches(page, alternative),
                )
            )
        match = await provider._locate(page, key, prefer_visible=True)  # noqa: SLF001
        results.append(
            SelectorCheckResult(
                key=key,
                selector=raw,
                alternatives=alternatives,
                matched_selector=match.matched,
                match_count=match.count,
                visible=match.visible,
            )
        )
    return results
