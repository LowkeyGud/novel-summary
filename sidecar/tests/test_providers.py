"""Tests for the provider layer (B1): GenericChatProvider, health check and
selector doctor — all against FakePage (no real browser).

The "fixture chat page" is the seeded selector map (fixture_selector_counts)
plus the fixture HTML in tests/fixtures/chat_page.html — it models the
generic ChatGPT-like site the seeded config describes.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from summarizer.config import parse_provider_config
from summarizer.errors import (
    CaptchaRequiredError,
    EmptyResponseError,
    LoginRequiredError,
    SelectorsStaleError,
)
from summarizer.health import HealthStatus, check_provider_health
from summarizer.providers.generic_chat import GenericChatProvider
from summarizer.selector_doctor import run_selector_doctor
from tests.fake_browser import FakeContext, FakePage, fixture_selector_counts

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture()
def config():
    return parse_provider_config(None)


@pytest.fixture(autouse=True)
def _fast_readiness(monkeypatch):
    """Readiness polls sleep for real; keep the suite instant."""
    from summarizer.providers import readiness

    monkeypatch.setattr(readiness, "UI_READY_POLL_MS", 0)


@pytest.fixture()
def chat_page():
    """A page whose DOM matches the seeded selectors ('ready' fixture)."""
    return FakePage(selector_counts=fixture_selector_counts(), html=(FIXTURES_DIR / "chat_page.html").read_text(encoding="utf-8"))


async def test_wait_for_response_rejects_the_previous_turn(monkeypatch, config):
    """A prompt that never reached the site must not be answered with the
    PREVIOUS chapter's (still visible, stable, stop-button-free) response."""
    monkeypatch.setattr("summarizer.extractor.CONFIRM_QUIET_S", 0.0)
    config = parse_provider_config('{"timing": {"response_stability_polls": 1}}')
    page = FakePage(selector_counts=fixture_selector_counts())
    page.current_text = "the previous chapter summary, still on screen"
    provider = GenericChatProvider(config)

    await provider.send_message(page, "summarize chapter 2")
    # The send silently failed: nothing new renders.
    with pytest.raises(EmptyResponseError):
        await provider.wait_for_response(page, timeout_ms=2000)


async def test_wait_for_response_accepts_a_new_turn(monkeypatch, config):
    monkeypatch.setattr("summarizer.extractor.CONFIRM_QUIET_S", 0.0)
    config = parse_provider_config('{"timing": {"response_stability_polls": 1}}')
    page = FakePage(selector_counts=fixture_selector_counts())
    page.current_text = "the previous chapter summary, still on screen"
    provider = GenericChatProvider(config)

    await provider.send_message(page, "summarize chapter 2")
    page.current_text = "a brand new chapter summary for chapter two"
    assert await provider.wait_for_response(page, timeout_ms=2000) == page.current_text


async def test_recover_chat_clicks_a_hung_stop_indicator(config):
    counts = fixture_selector_counts(**{"button[aria-label*='Stop']": 1})
    page = FakePage(selector_counts=counts)
    provider = GenericChatProvider(config)
    assert await provider.recover_chat(page) is True
    assert "button[aria-label*='Stop']" in page.clicks


async def test_page_is_unusable_without_a_composer(config):
    counts = fixture_selector_counts(**{"textarea": 0, "[contenteditable='true']": 0})
    page = FakePage(selector_counts=counts)
    assert await GenericChatProvider(config).is_page_usable(page) is False


def context_with(page):
    async def factory():
        return FakeContext([page])

    return factory


# ---------------------------------------------------------------------------
# GenericChatProvider — selector-driven automation
# ---------------------------------------------------------------------------


async def test_create_chat_navigates_and_clicks_new_chat(config, chat_page):
    provider = GenericChatProvider(config)
    await provider.create_chat(chat_page)
    assert chat_page.goto_calls == [config.url]
    assert chat_page.clicks == ["a[href='/new']"]  # first matching alternative


async def test_create_chat_missing_new_chat_button_is_not_fatal(config):
    counts = fixture_selector_counts(**{"a[href='/new']": 0, "button[aria-label*='New chat']": 0})
    page = FakePage(selector_counts=counts)
    provider = GenericChatProvider(config)
    await provider.create_chat(page)  # no raise — base URL opens a fresh chat


async def test_create_chat_login_wall_raises(config):
    """A login affordance with no composer is positive evidence of a logout."""
    counts = fixture_selector_counts(**{
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "textarea": 0, "[contenteditable='true']": 0,
        "button:has-text('Log in')": 1,
    })
    page = FakePage(selector_counts=counts)
    provider = GenericChatProvider(config, ready_timeout_ms=50)
    with pytest.raises(LoginRequiredError):
        await provider.create_chat(page)


async def test_create_chat_never_rendered_is_selectors_stale(config):
    """No composer and no login evidence is NOT a logout (the Duck.ai bug)."""
    counts = fixture_selector_counts(**{
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "textarea": 0, "[contenteditable='true']": 0,
    })
    page = FakePage(selector_counts=counts)
    provider = GenericChatProvider(config, ready_timeout_ms=5)
    with pytest.raises(SelectorsStaleError) as excinfo:
        await provider.create_chat(page)
    assert "never became interactive" in excinfo.value.message
    assert excinfo.value.code.value == "selectors_stale"


async def test_send_message_fills_input_and_clicks_send(config, chat_page):
    provider = GenericChatProvider(config)
    await provider.send_message(chat_page, "Summarize this chapter.")
    assert chat_page.fills == [("textarea", "Summarize this chapter.")]
    assert chat_page.clicks == ["button[type='submit']"]


async def test_send_message_falls_back_to_enter_without_send_button(config):
    counts = fixture_selector_counts(**{"button[type='submit']": 0, "button[aria-label*='Send']": 0})
    page = FakePage(selector_counts=counts)
    provider = GenericChatProvider(config)
    await provider.send_message(page, "hi")
    assert page.presses == [("textarea", "Enter")]


async def test_send_message_second_alternative_used_when_first_missing(config):
    counts = fixture_selector_counts(**{"textarea": 0, "[contenteditable='true']": 2})
    page = FakePage(selector_counts=counts)
    provider = GenericChatProvider(config)
    await provider.send_message(page, "hi")
    assert page.fills == [("[contenteditable='true']", "hi")]


async def test_send_message_stale_selectors_raise(config):
    counts = fixture_selector_counts(**{"textarea": 0, "[contenteditable='true']": 0})
    page = FakePage(selector_counts=counts)
    provider = GenericChatProvider(config)
    with pytest.raises(SelectorsStaleError):
        await provider.send_message(page, "hi")


async def test_captcha_wall_raises_immediately(config):
    """A challenge wall replaces the chat UI — no usable composer (Round 1
    corroboration: text markers need the composer gone/disabled to count)."""
    html = '<html><body>Please verify you are human to continue</body></html>'
    counts = fixture_selector_counts(**{"textarea": 0, "[contenteditable='true']": 0})
    page = FakePage(selector_counts=counts, html=html)
    provider = GenericChatProvider(config)
    with pytest.raises(CaptchaRequiredError):
        await provider.send_message(page, "hi")
    assert page.fills == []  # nothing sent into a walled page


async def test_captcha_text_with_usable_composer_is_not_a_wall(config):
    """Round 1: chapter prose mentioning challenges never pauses a send."""
    html = '<html><body>Please verify you are human to continue</body></html>'
    page = FakePage(selector_counts=fixture_selector_counts(), html=html)
    provider = GenericChatProvider(config)
    await provider.send_message(page, "hi")
    assert page.fills  # the composer was usable — no wall


async def test_wait_for_response_returns_extracted_text(config):
    page = FakePage()
    page.primary_behavior = "immediate"
    page.current_text = "The hero crossed the river at dawn and met the elder."
    provider = GenericChatProvider(config)
    text = await provider.wait_for_response(page, timeout_ms=5000)
    assert "hero crossed the river" in text


async def test_is_logged_in_heuristics(config):
    provider = GenericChatProvider(config)
    assert await provider.is_logged_in(FakePage(selector_counts=fixture_selector_counts())) is True
    # No avatar but a visible chat input — mainstream sites gate it on login.
    counts = fixture_selector_counts(**{".user-avatar": 0, "[data-testid='profile']": 0})
    assert await provider.is_logged_in(FakePage(selector_counts=counts)) is True
    # Neither indicator nor input — logged out.
    counts = fixture_selector_counts(**{
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "textarea": 0, "[contenteditable='true']": 0,
    })
    assert await provider.is_logged_in(FakePage(selector_counts=counts)) is False


async def test_is_logged_in_true_with_guest_composer(config):
    """A guest-capable site is usable while signed out.

    ChatGPT's logged-out landing page shows a guest composer AND Log in
    buttons; anonymous chat works there (verified live), so the run-gating
    check answers True (usable) and the Log in affordance stays purely
    informational via looks_signed_out().
    """
    provider = GenericChatProvider(config)
    counts = fixture_selector_counts(**{
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "button:has-text('Log in')": 1,
    })
    page = FakePage(selector_counts=counts)
    assert await provider.is_logged_in(page) is True
    assert await provider.looks_signed_out(page) is True


async def test_looks_signed_out_negative(config):
    """The fixture chat page (avatar visible, no Log in button) reads signed in."""
    provider = GenericChatProvider(config)
    page = FakePage(selector_counts=fixture_selector_counts())
    assert await provider.looks_signed_out(page) is False


# ---------------------------------------------------------------------------
# Health check — verdicts against the fixture chat page
# ---------------------------------------------------------------------------


async def test_health_ready_against_fixture_chat_page(config, chat_page):
    health = await check_provider_health(config, context_factory=context_with(chat_page))
    assert health.status == HealthStatus.READY
    assert health.ready is True
    assert health.logged_in is True
    keys = {c.key for c in health.checks}
    assert {"input", "response_container", "send_button", "stop_button", "new_chat_button", "login_indicator"} <= keys
    by_key = {c.key: c for c in health.checks}
    assert by_key["input"].matched_selector == "textarea"
    assert by_key["input"].match_count == 1


async def test_health_login_required(config):
    counts = fixture_selector_counts(**{
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "textarea": 0, "[contenteditable='true']": 0,
        "button:has-text('Log in')": 1,
    })
    page = FakePage(selector_counts=counts)
    health = await check_provider_health(config, context_factory=context_with(page))
    assert health.status == HealthStatus.LOGIN_REQUIRED
    assert health.logged_in is False


async def test_health_not_ready_is_selectors_stale_not_login(config):
    """A page that never mounts its composer is a loading/selector problem."""
    counts = fixture_selector_counts(**{
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "textarea": 0, "[contenteditable='true']": 0,
    })
    page = FakePage(selector_counts=counts)
    health = await check_provider_health(
        config, context_factory=context_with(page), ready_timeout_ms=5
    )
    assert health.status == HealthStatus.SELECTORS_STALE
    # Unknown, not signed out: the page never rendered.
    assert health.logged_in is None
    assert "not a sign-in problem" in health.message
    assert page.reload_calls  # one reload is attempted before giving up


async def test_health_selectors_stale_after_redesign(config):
    # The site redesigned: no input element matches any alternative.
    counts = fixture_selector_counts(**{"textarea": 0, "[contenteditable='true']": 0})
    page = FakePage(selector_counts=counts)
    health = await check_provider_health(
        config, context_factory=context_with(page), ready_timeout_ms=5
    )
    assert health.status == HealthStatus.SELECTORS_STALE
    assert "input" in health.message


async def test_health_ready_on_empty_chat(config):
    """No assistant reply in the DOM yet (empty chat) — ready, with caveat.

    The health check never sends a message, so response_container cannot
    match on a fresh conversation; the extractor verifies it at run time.
    """
    counts = fixture_selector_counts(**{
        "[data-message-author-role='assistant']": 0,
        ".assistant-message": 0,
    })
    page = FakePage(selector_counts=counts)
    health = await check_provider_health(config, context_factory=context_with(page))
    assert health.status == HealthStatus.READY
    assert health.logged_in is True
    assert "response_container" in health.message
    assert "empty chat" in health.message


async def test_health_ready_with_guest_mode(config):
    """Signed-out guest page with a composer — ready, honestly labelled."""
    counts = fixture_selector_counts(**{
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "button:has-text('Log in')": 1,
        "[data-message-author-role='assistant']": 0,
        ".assistant-message": 0,
    })
    page = FakePage(selector_counts=counts)
    health = await check_provider_health(config, context_factory=context_with(page))
    assert health.status == HealthStatus.READY
    assert health.logged_in is False
    assert "Guest mode" in health.message


async def test_health_unreachable(config, chat_page):
    async def broken_goto(url, timeout=0, wait_until="load"):
        raise RuntimeError("network down")

    chat_page.goto = broken_goto
    health = await check_provider_health(config, context_factory=context_with(chat_page))
    assert health.status == HealthStatus.UNREACHABLE


# ---------------------------------------------------------------------------
# Selector doctor — per-alternative report + evidence artifacts
# ---------------------------------------------------------------------------


async def test_doctor_reports_ready_and_saves_artifacts(config, chat_page, tmp_path):
    report = await run_selector_doctor(
        config, artifacts_dir=tmp_path / "artifacts",
        context_factory=context_with(chat_page),
    )
    assert report.status == HealthStatus.READY
    assert report.logged_in is True
    assert report.checks
    input_check = next(c for c in report.checks if c.key == "input")
    assert [a.selector for a in input_check.alternatives] == ["textarea", "[contenteditable='true']"]
    assert input_check.alternatives[0].match_count == 1
    assert input_check.matched_selector == "textarea"

    assert report.screenshot_path and Path(report.screenshot_path).is_file()
    assert report.html_path and Path(report.html_path).is_file()
    assert "assistant-message" in Path(report.html_path).read_text(encoding="utf-8")


async def test_doctor_ready_with_empty_chat_caveat(config, tmp_path):
    """Input matches but the page has no assistant reply yet — ready, caveat.

    ChatGPT's base URL always opens a fresh empty chat, so the doctor (which
    never sends a message) can never see a reply; response_container is
    verified during the run instead of failing the verdict here.
    """
    counts = fixture_selector_counts(**{
        "[data-message-author-role='assistant']": 0,
        ".assistant-message": 0,
    })
    page = FakePage(selector_counts=counts)
    report = await run_selector_doctor(
        config, artifacts_dir=tmp_path / "artifacts3",
        context_factory=context_with(page),
    )
    assert report.status == HealthStatus.READY
    assert report.logged_in is True
    assert "response_container" in report.message
    assert "empty chat" in report.message
    response_check = next(c for c in report.checks if c.key == "response_container")
    assert response_check.matched_selector is None
    assert all(a.match_count == 0 for a in response_check.alternatives)


async def test_doctor_ready_with_guest_mode_caveat(config, tmp_path):
    """Signed-out guest page with a composer: usable → ready + guest note.

    ChatGPT logged out shows Log in buttons AND a working guest composer
    (verified live in real Edge), so the verdict is ready while the report
    honestly says the session is not signed in.
    """
    counts = fixture_selector_counts(**{
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "button:has-text('Log in')": 1,
        "[data-message-author-role='assistant']": 0,
        ".assistant-message": 0,
    })
    page = FakePage(selector_counts=counts)
    report = await run_selector_doctor(
        config, artifacts_dir=tmp_path / "artifacts4",
        context_factory=context_with(page),
    )
    assert report.status == HealthStatus.READY
    assert report.logged_in is False
    assert "Guest mode" in report.message
    assert "empty chat" in report.message


async def test_doctor_identifies_missing_selector_and_saves_artifacts(config, tmp_path):
    """The critical acceptance case: a redesigned page is pinpointed."""
    counts = fixture_selector_counts(**{"textarea": 0, "[contenteditable='true']": 0})
    page = FakePage(selector_counts=counts)
    report = await run_selector_doctor(
        config, artifacts_dir=tmp_path / "artifacts2",
        context_factory=context_with(page),
        ready_timeout_ms=5,
    )
    assert report.status == HealthStatus.SELECTORS_STALE
    assert "input" in report.message
    input_check = next(c for c in report.checks if c.key == "input")
    assert input_check.matched_selector is None
    assert all(a.match_count == 0 for a in input_check.alternatives)
    # The response container is still healthy — the doctor distinguishes per key.
    container_check = next(c for c in report.checks if c.key == "response_container")
    assert container_check.ok
    # Evidence artifacts exist even for failing runs.
    assert report.screenshot_path and Path(report.screenshot_path).is_file()
    assert report.html_path and Path(report.html_path).is_file()


async def test_doctor_flags_optional_missing_keys_without_stale_status(config, tmp_path):
    """A missing send button is noted, but Enter-submit sites are valid."""
    counts = fixture_selector_counts(**{"button[type='submit']": 0, "button[aria-label*='Send']": 0})
    page = FakePage(selector_counts=counts)
    report = await run_selector_doctor(
        config, artifacts_dir=tmp_path / "artifacts3",
        context_factory=context_with(page),
    )
    assert report.status == HealthStatus.READY
    assert "send_button" in report.message


async def test_doctor_unreachable(config):
    page = FakePage()

    async def broken_goto(url, timeout=0, wait_until="load"):
        raise RuntimeError("dns fail")

    page.goto = broken_goto
    report = await run_selector_doctor(
        config, artifacts_dir=None, context_factory=context_with(page),
    )
    assert report.status == HealthStatus.UNREACHABLE


async def test_doctor_context_failure_reports_error(config):
    async def broken_factory():
        raise RuntimeError("no browser")

    report = await run_selector_doctor(
        config, artifacts_dir=None, context_factory=broken_factory,
    )
    assert report.status == HealthStatus.ERROR


# ---------------------------------------------------------------------------
# Page readiness (B4) — the Duck.ai false login_required
# ---------------------------------------------------------------------------


class HydratingPage(FakePage):
    """A client-rendered page whose composer appears after N probes."""

    def __init__(self, appear_after: int = 3, **kwargs):
        super().__init__(**kwargs)
        self.appear_after = appear_after
        self._textarea_probes = 0

    def count_for(self, selector: str) -> int:
        if selector == "textarea":
            self._textarea_probes += 1
            if self._textarea_probes < self.appear_after:
                return 0
        return super().count_for(selector)


DUCKDUCKGO_CHALLENGE = (
    "Unfortunately, bots use DuckDuckGo too. Please complete the following "
    "challenge to confirm this prompt was made by a human. Select all squares "
    "containing a duck:"
)


async def test_health_waits_for_hydration_then_ready(config):
    page = HydratingPage(appear_after=3, selector_counts=fixture_selector_counts())
    health = await check_provider_health(
        config, context_factory=context_with(page), ready_timeout_ms=500
    )
    assert health.status == HealthStatus.READY
    assert health.logged_in is True


async def test_create_chat_waits_for_hydration(config):
    page = HydratingPage(appear_after=3, selector_counts=fixture_selector_counts())
    provider = GenericChatProvider(config, ready_timeout_ms=500)
    await provider.create_chat(page)
    assert page.clicks == ["a[href='/new']"]


async def test_create_chat_disabled_composer_is_not_ready(config):
    page = FakePage(selector_counts=fixture_selector_counts())
    page.enabled["textarea"] = False
    provider = GenericChatProvider(config, ready_timeout_ms=5)
    with pytest.raises(SelectorsStaleError):
        await provider.create_chat(page)


async def test_doctor_waits_for_hydration_and_captures(config, tmp_path):
    page = HydratingPage(appear_after=3, selector_counts=fixture_selector_counts())
    report = await run_selector_doctor(
        config,
        artifacts_dir=tmp_path / "hydrated",
        context_factory=context_with(page),
        ready_timeout_ms=500,
    )
    assert report.status == HealthStatus.READY
    assert report.screenshot_path and Path(report.screenshot_path).is_file()
    assert report.html_path and Path(report.html_path).is_file()


# ---------------------------------------------------------------------------
# Challenge / block detection
# ---------------------------------------------------------------------------


async def test_duckduckgo_challenge_is_a_human_step(config):
    page = FakePage(selector_counts=fixture_selector_counts())
    page.visible_text = DUCKDUCKGO_CHALLENGE
    provider = GenericChatProvider(config, ready_timeout_ms=50)
    with pytest.raises(CaptchaRequiredError):
        await provider.create_chat(page)

    health = await check_provider_health(
        config, context_factory=context_with(page), ready_timeout_ms=50
    )
    assert health.status == HealthStatus.LOGIN_REQUIRED
    assert "verification challenge" in health.message


async def test_marker_inside_script_does_not_trip(config):
    page = FakePage(
        selector_counts=fixture_selector_counts(),
        html='<html><body><script>var t="verify you are human";</script></body></html>',
    )
    page.visible_text = ""  # genuinely blank visible page
    provider = GenericChatProvider(config)
    await provider.send_message(page, "hi")
    assert page.fills  # nothing was mistaken for a wall


async def test_wall_detected_mid_response_wait(monkeypatch, config):
    import asyncio

    monkeypatch.setattr("summarizer.providers.generic_chat._WALL_WATCH_INTERVAL_S", 0.01)
    page = FakePage(selector_counts=fixture_selector_counts())
    page.primary_behavior = "pend"  # the completion wait would otherwise hang
    provider = GenericChatProvider(config)

    async def raise_challenge():
        await asyncio.sleep(0.03)
        page.visible_text = DUCKDUCKGO_CHALLENGE
        # The challenge replaces the chat UI: no usable composer left
        # (Round 1 corroboration for text-marker wall hits).
        page.selector_counts = fixture_selector_counts(
            **{"textarea": 0, "[contenteditable='true']": 0}
        )

    flipper = asyncio.ensure_future(raise_challenge())
    with pytest.raises(CaptchaRequiredError):
        await provider.wait_for_response(page, timeout_ms=5000)
    await flipper


# ---------------------------------------------------------------------------
# Human-step tabs stay open
# ---------------------------------------------------------------------------


async def test_create_new_chat_keeps_page_on_human_step(config):
    from summarizer.providers.base import preserved_human_step_page

    counts = fixture_selector_counts(**{
        "textarea": 0, "[contenteditable='true']": 0,
        "button:has-text('Log in')": 1,
    })
    page = FakePage(selector_counts=counts)
    provider = GenericChatProvider(config, ready_timeout_ms=50)
    context = FakeContext([page])
    with pytest.raises(LoginRequiredError):
        await provider.create_new_chat(context)
    assert page.closed is False
    assert preserved_human_step_page() is page

    # The next attempt releases the preserved sign-in window.
    context.queue_page(FakePage(selector_counts=fixture_selector_counts()))
    await provider.create_new_chat(context)
    assert page.closed is True
    assert preserved_human_step_page() is None


async def test_create_new_chat_closes_page_on_generic_error(config):
    from summarizer.providers.base import preserved_human_step_page

    class BrokenProvider(GenericChatProvider):
        async def create_chat(self, page):
            raise RuntimeError("boom")

    page = FakePage()
    with pytest.raises(RuntimeError):
        await BrokenProvider(config).create_new_chat(FakeContext([page]))
    assert page.closed is True
    assert preserved_human_step_page() is None


async def test_doctor_keeps_page_open_for_login(config, tmp_path):
    from summarizer.selector_doctor import close_human_step_page

    counts = fixture_selector_counts(**{
        "textarea": 0, "[contenteditable='true']": 0,
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "button:has-text('Log in')": 1,
    })
    page = FakePage(selector_counts=counts)
    report = await run_selector_doctor(
        config,
        artifacts_dir=tmp_path / "human",
        context_factory=context_with(page),
        ready_timeout_ms=50,
    )
    assert report.status == HealthStatus.LOGIN_REQUIRED
    assert page.closed is False
    await close_human_step_page()
    assert page.closed is True


async def test_doctor_closes_previous_human_step_page(config, tmp_path):
    from summarizer.selector_doctor import close_human_step_page

    counts = fixture_selector_counts(**{
        "textarea": 0, "[contenteditable='true']": 0,
        ".user-avatar": 0, "[data-testid='profile']": 0,
        "button:has-text('Log in')": 1,
    })
    first = FakePage(selector_counts=counts)
    await run_selector_doctor(
        config,
        artifacts_dir=tmp_path / "one",
        context_factory=context_with(first),
        ready_timeout_ms=50,
    )
    second = FakePage(selector_counts=counts)
    await run_selector_doctor(
        config,
        artifacts_dir=tmp_path / "two",
        context_factory=context_with(second),
        ready_timeout_ms=50,
    )
    assert first.closed is True
    assert second.closed is False
    await close_human_step_page()
