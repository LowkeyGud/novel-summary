"""Limit-banner false-alarm regression + region-scoped detection tests.

The real incident: ChatGPT replied normally, but the job paused with
``quota_exceeded`` ("rate-limit banner detected (matched: 'slow down')") —
the phrase came from the novel text pasted INTO the conversation, not from
a site banner. These tests pin the redesigned contract:

* limit signals are only read from configurable ``limit_regions`` (toasts,
  alerts, dialogs, banners) and NEVER from page-wide innerText;
* message containers (user + assistant turns) are excluded everywhere;
* markers match with word boundaries and honor ``ignore_patterns``;
* a hit requires corroboration (input disabled / limit dialog / response
  that failed to complete);
* a confirmed hit carries evidence (selector, snippet, screenshot).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from summarizer.anomalies import classify_anomaly_text, marker_matches
from summarizer.config import parse_provider_config
from summarizer.errors import QuotaExhaustedError, RateLimitCooldownError
from summarizer.providers.generic_chat import GenericChatProvider

#: The chapter text from the real incident — every risky phrase present.
INCIDENT_CHAPTER_TEXT = (
    "The old master warned the recruit: slow down when you cross the marshes. "
    "Their scouts had hit a rate limit on the mountain pass and were told to "
    "try again later, once the fog lifted."
)


async def _async_val(val):
    return val


# ---------------------------------------------------------------------------
# Reproduction: limit phrases inside the conversation must never pause a job
# ---------------------------------------------------------------------------


def _conversation_page(*, include_limit_phrases: bool) -> SimpleNamespace:
    """A fake chat page carrying the chapter text in BOTH user + assistant turns."""

    user_turn = INCIDENT_CHAPTER_TEXT if include_limit_phrases else "Plain chapter text."
    assistant_turn = (
        "Summary: the master urged the recruit to slow down at the marshes; "
        "the scouts were told to try again later."
        if include_limit_phrases
        else "Summary: a quiet crossing."
    )
    body = (
        "<html><body>"
        f"<div data-message-author-role='user'>{user_turn}</div>"
        f"<div data-message-author-role='assistant'>{assistant_turn}</div>"
        "<textarea></textarea><button type='submit'>Send</button>"
        "</body></html>"
    )

    class ConversationPage:
        url = "https://example.com/chat"

        def __init__(self) -> None:
            self.screenshots: list[str] = []

        def locator(self, _sel: str):
            return SimpleNamespace(
                count=lambda: _async_val(0),
                first=SimpleNamespace(is_visible=lambda: _async_val(False)),
            )

        async def evaluate(self, js: str, arg=None):
            # The OLD detector read this page-wide text wholesale.
            if "document.body && document.body.innerText" in js:
                return f"{user_turn}\n{assistant_turn}"
            return None

    return ConversationPage()


async def test_limit_phrases_in_conversation_never_pause_the_job() -> None:
    """Reproduction of the incident: markers inside messages are not banners."""
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=True)

    # No QuotaExhaustedError / RateLimitCooldownError may escape — the AI
    # answered normally; the phrases live in the user + assistant turns.
    await provider._raise_if_quota_or_anomaly(page, check_network=True)


async def test_limit_phrases_after_completed_response_never_pause() -> None:
    """Even with a region hit, a COMPLETED response means NO limit wall."""
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=True)
    page.evaluate = _region_eval(
        regions=[
            {
                "selector": "[role='status']",
                "text": "slow down",
                "visible": True,
                "dialog": False,
            }
        ],
        input_disabled=False,
    )
    await provider._raise_if_quota_or_anomaly(
        page, check_network=True, response_completed=True
    )


# ---------------------------------------------------------------------------
# Positive: a REAL banner still pauses, with corroboration + evidence
# ---------------------------------------------------------------------------


def _region_eval(regions, *, input_disabled, content_fingerprints=("final",)):
    """Build an evaluate implementing the ``__nsLimitRegions`` probe contract.

    ``content_fingerprints`` feeds the extractor's response-cleaner probe in
    order (per call) — the corroboration growth check reads those.
    """
    calls = {"reads": 0}

    async def evaluate(js: str, arg=None):
        if "__nsLimitRegions" in js:
            requested = list((arg or {}).get("regions") or [])
            found = [r for r in regions if r["selector"] in requested]
            return {"regions": found, "input_disabled": input_disabled}
        if "el.cloneNode(true)" in js:
            index = min(calls["reads"], len(content_fingerprints) - 1)
            calls["reads"] += 1
            return {
                "text": "partial answer",
                "content": content_fingerprints[index],
                "html": "",
            }
        return None

    return evaluate


async def _attach_screenshot(page) -> None:
    async def screenshot(path: str = "", full_page: bool = False) -> None:
        page.screenshots.append(path)
        with open(path, "wb") as fh:  # tiny marker file for artifact checks
            fh.write(b"fake-png")

    page.screenshot = screenshot


async def test_real_limit_banner_with_disabled_input_pauses_with_evidence(
    temp_data_dir: Path,
) -> None:
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.evaluate = _region_eval(
        regions=[
            {
                "selector": "[role='alert']",
                "text": "You've reached your usage cap. Slow down and try again later.",
                "visible": True,
                "dialog": False,
            }
        ],
        input_disabled=True,
    )
    await _attach_screenshot(page)

    with pytest.raises(QuotaExhaustedError) as excinfo:
        await provider._raise_if_quota_or_anomaly(page, check_network=True)
    details = excinfo.value.details
    assert details["matched_selector"] == "[role='alert']"
    assert "usage cap" in details["snippet"]
    assert excinfo.value.artifact_path  # screenshot evidence saved
    assert page.screenshots and str(temp_data_dir) in page.screenshots[0]


async def test_limit_dialog_corroborates_without_input_probe(
    temp_data_dir: Path,
) -> None:
    """A modal limit dialog is positive evidence on its own."""
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.evaluate = _region_eval(
        regions=[
            {
                "selector": "[role='dialog']",
                "text": "You've hit your daily message limit.",
                "visible": True,
                "dialog": True,
            }
        ],
        input_disabled=False,
    )
    await _attach_screenshot(page)
    with pytest.raises(QuotaExhaustedError):
        await provider._raise_if_quota_or_anomaly(page, check_network=True)


async def test_uncorroborated_banner_hit_is_ignored() -> None:
    """Region text alone, with no disabled input/dialog and a response still
    growing, must NOT pause the job (the mid-stream false-alarm case)."""
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.evaluate = _region_eval(
        regions=[
            {
                "selector": "[role='status']",
                "text": "slow down",
                "visible": True,
                "dialog": False,
            }
        ],
        input_disabled=False,
        content_fingerprints=("fp-1", "fp-2"),  # keeps growing
    )
    await provider._raise_if_quota_or_anomaly(page, check_network=True)


async def test_stalled_output_corroborates_a_banner_hit(temp_data_dir: Path) -> None:
    """No output growth across the window + banner = confirmed limit wall."""
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.evaluate = _region_eval(
        regions=[
            {
                "selector": "[role='alert']",
                "text": "You've reached your daily message limit.",
                "visible": True,
                "dialog": False,
            }
        ],
        input_disabled=False,
        content_fingerprints=("fp-same", "fp-same"),  # stalled
    )
    await _attach_screenshot(page)
    with pytest.raises(QuotaExhaustedError):
        await provider._raise_if_quota_or_anomaly(page, check_network=True)


# ---------------------------------------------------------------------------
# ignore_patterns + word boundaries
# ---------------------------------------------------------------------------


async def test_ignore_pattern_suppresses_a_matched_banner(
    temp_data_dir: Path,
) -> None:
    cfg = parse_provider_config('{"quota_detect": {"ignore_patterns": ["usage cap"]}}')
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.evaluate = _region_eval(
        regions=[
            {
                "selector": "[role='alert']",
                "text": "You've reached your usage cap.",
                "visible": True,
                "dialog": False,
            }
        ],
        input_disabled=True,
    )
    await _attach_screenshot(page)
    await provider._raise_if_quota_or_anomaly(page, check_network=True)


def test_marker_matches_uses_word_boundaries() -> None:
    assert marker_matches("Please slow down now.", "slow down")
    assert marker_matches("Rate limit reached.", "rate limit")
    # No false match inside a longer word or glued compound.
    assert not marker_matches("They slowed downhill.", "slow down")
    assert not marker_matches("ratelimits", "rate limit")


def test_classify_anomaly_still_classifies_real_banners() -> None:
    q = classify_anomaly_text("You have reached your daily message limit (quota exceeded).")
    assert q is not None and q.kind == "quota"
    rl = classify_anomaly_text("Too many requests. Try again in 45 seconds.")
    assert rl is not None and rl.kind == "rate_limit" and rl.cooldown_seconds == 45.0


def test_classify_anomaly_ignore_patterns_suppress_region_text() -> None:
    report = classify_anomaly_text(
        "You've reached your usage cap.",
        ignore_patterns=["usage cap"],
    )
    assert report is None
    report = classify_anomaly_text("Slow down. Try again in 30 seconds.")
    assert report is not None and report.cooldown_seconds == 30.0


# ---------------------------------------------------------------------------
# Cooldown parsing still works from region text only
# ---------------------------------------------------------------------------


async def test_short_cooldown_from_region_waits_instead_of_pausing(
    temp_data_dir: Path,
) -> None:
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.evaluate = _region_eval(
        regions=[
            {
                "selector": "[role='alert']",
                "text": "Rate limit reached. Please try again in 25 seconds.",
                "visible": True,
                "dialog": False,
            }
        ],
        input_disabled=True,
    )
    await _attach_screenshot(page)
    with pytest.raises(RateLimitCooldownError) as excinfo:
        await provider._raise_if_quota_or_anomaly(page, check_network=True)
    assert excinfo.value.cooldown_seconds == 25.0


# ---------------------------------------------------------------------------
# Non-fatal toggle + captcha/login scoping
# ---------------------------------------------------------------------------


async def test_treat_limit_as_fatal_false_yields_retryable_error(
    temp_data_dir: Path,
) -> None:
    cfg = parse_provider_config('{"treat_limit_as_fatal": false}')
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.evaluate = _region_eval(
        regions=[
            {
                "selector": "[role='alert']",
                "text": "You've reached your daily message limit.",
                "visible": True,
                "dialog": False,
            }
        ],
        input_disabled=True,
    )
    await _attach_screenshot(page)
    # NOT a QuotaExhaustedError — a retryable cooldown attempt instead.
    with pytest.raises(RateLimitCooldownError):
        await provider._raise_if_quota_or_anomaly(page, check_network=True)


async def test_captcha_marker_in_conversation_never_raises() -> None:
    """Chapter prose about CAPTCHAs inside messages must not pause a run."""
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.excluded_visible_text = "No challenge here."
    await provider._raise_if_blocked(page)


async def test_captcha_text_with_usable_composer_is_noise() -> None:
    """Marker outside messages but composer still editable = site noise."""
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.excluded_visible_text = "Please verify you are human to continue."
    # locator probe for the composer matches the <textarea> in the body.
    textarea_counts = {"textarea": 1}

    def locator(sel: str):
        return SimpleNamespace(
            count=lambda: _async_val(textarea_counts.get(sel, 0)),
            first=SimpleNamespace(is_visible=lambda: _async_val(textarea_counts.get(sel, 0) > 0)),
        )

    page.locator = locator
    # _is_editable JS probe returns True (editable) → noise → no raise.
    await provider._raise_if_blocked(page)


async def test_captcha_text_with_disabled_composer_raises(temp_data_dir: Path) -> None:
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = _conversation_page(include_limit_phrases=False)
    page.excluded_visible_text = "Please verify you are human to continue."
    await provider._raise_if_blocked(page)  # no composer at all → positive
