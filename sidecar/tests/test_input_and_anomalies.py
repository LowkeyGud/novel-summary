"""Tests for input verification/truncation/attachment, copy/markdown capture, anomalies, and profile dirs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from summarizer.anomalies import classify_anomaly_text, parse_cooldown_seconds
from summarizer.browser import get_ai_profile_dir, is_target_closed_error
from summarizer.config import parse_provider_config
from summarizer.errors import BrowserClosedError, QuotaExhaustedError, RateLimitCooldownError
from summarizer.extractor import (
    capture_via_copy_button,
    dom_html_to_markdown,
    poll_until_stable,
)
from summarizer.input_handler import submit_input_text
from summarizer.providers.generic_chat import GenericChatProvider
from tests.fake_browser import VirtualClock


def test_parse_cooldown_seconds_variants() -> None:
    assert parse_cooldown_seconds("Please try again in 30 seconds.") == 30.0
    assert parse_cooldown_seconds("Rate limit reached. Wait 2 minutes.") == 120.0
    assert parse_cooldown_seconds("Available again in 1 hour 15 minutes") == 4500.0
    assert parse_cooldown_seconds("Try again in 3m 20s") == 200.0
    assert parse_cooldown_seconds("Nothing timed here") is None


def test_classify_anomaly_distinguishes_quota_cooldown_and_network() -> None:
    q = classify_anomaly_text("You have reached your daily message limit (quota exceeded).")
    assert q is not None and q.kind == "quota"

    rl = classify_anomaly_text("Too many requests. Try again in 45 seconds.")
    assert rl is not None and rl.kind == "rate_limit" and rl.cooldown_seconds == 45.0

    net = classify_anomaly_text("Network error in body stream.", regenerate_visible=True)
    assert net is not None and net.kind == "network_error" and net.can_regenerate is True


def test_dom_html_to_markdown_preserves_structure() -> None:
    html = (
        "<h2>Chapter Summary</h2>"
        "<p><strong>Lin Feng</strong> crossed the <em>iron bridge</em>.</p>"
        "<ul><li>Met the ferryman</li><li>Inspected the <code>ledger</code></li></ul>"
        "<blockquote><p>Keep watch until dawn.</p></blockquote>"
    )
    md = dom_html_to_markdown(html)
    assert "## Chapter Summary" in md
    assert "**Lin Feng** crossed the *iron bridge*." in md
    assert "- Met the ferryman" in md
    assert "`ledger`" in md
    assert "> Keep watch until dawn." in md


async def test_poll_until_stable_enforces_stable_for_ms() -> None:
    vclock = VirtualClock()
    calls = 0

    async def read() -> str:
        nonlocal calls
        calls += 1
        return "Stable answer"

    text = await poll_until_stable(
        read,
        required_polls=2,
        poll_interval_s=0.5,
        stable_for_ms=1500,
        timeout_s=10,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "Stable answer"
    assert vclock.now >= 1.5
    assert calls >= 4


async def test_submit_input_text_cdp_paste_and_verification() -> None:
    inserted: list[str] = []

    class FakeCdp:
        async def send(self, method: str, params: dict) -> None:
            if method == "Input.insertText":
                inserted.append(params["text"])
                page_state["val"] = params["text"]

        async def detach(self) -> None:
            return None

    page_state = {"val": ""}

    class FakeLoc:
        @property
        def first(self):
            return self

        async def click(self) -> None:
            return None

        async def fill(self, txt: str) -> None:
            page_state["val"] = txt

        async def press(self, key: str) -> None:
            return None

        async def evaluate(self, js: str, arg=None):
            return page_state["val"]

    class FakePageObj:
        context = SimpleNamespace(new_cdp_session=lambda _p: _async_val(FakeCdp()))

        def locator(self, _sel: str):
            return SimpleNamespace(count=lambda: _async_val(0), first=FakeLoc())

    long_prompt = "Paragraph " * 250  # > 1500 chars -> triggers CDP paste
    res = await submit_input_text(
        FakePageObj(), FakeLoc(), "textarea", long_prompt, strategy="auto"
    )
    assert res.ok is True
    assert res.verified is True
    assert res.method == "cdp_paste"
    assert inserted == [long_prompt]


async def test_submit_input_text_handles_attachment_conversion() -> None:
    page_state = {"val": "", "has_attachment": True}

    class FakeLoc:
        @property
        def first(self):
            return self

        async def fill(self, txt: str) -> None:
            # Site converts long paste into attachment and clears textarea!
            page_state["val"] = ""

        async def evaluate(self, js: str, arg=None):
            return page_state["val"]

    class FakePageObj:
        context = None

        def locator(self, sel: str):
            cnt = 1 if ("attachment" in sel and page_state["has_attachment"]) else 0
            return SimpleNamespace(
                count=lambda: _async_val(cnt),
                first=SimpleNamespace(is_visible=lambda: _async_val(cnt > 0)),
            )

    res = await submit_input_text(
        FakePageObj(), FakeLoc(), "textarea", "Very long chapter " * 120, strategy="fill"
    )
    assert res.ok is True
    assert res.verified is True
    assert res.converted_to_attachment is True


async def test_submit_input_text_handles_truncation_by_refitting() -> None:
    page_state = {"val": ""}

    class FakeLoc:
        @property
        def first(self):
            return self

        async def fill(self, txt: str) -> None:
            # Site truncates anything over 120 chars.
            page_state["val"] = txt[:120]

        async def evaluate(self, js: str, arg=None):
            return page_state["val"]

    class FakePageObj:
        context = None

        def locator(self, _sel: str):
            return SimpleNamespace(count=lambda: _async_val(0), first=self)

    long_prompt = "Summarize:\n" + ("Word " * 80)
    res = await submit_input_text(
        FakePageObj(), FakeLoc(), "textarea", long_prompt, strategy="fill"
    )
    assert res.ok is True
    assert res.truncated is True
    assert len(res.final_text) <= 120
    assert "truncated" in res.final_text


async def test_capture_via_copy_button_reads_copied_markdown() -> None:
    copied = {"text": "## Copied Markdown\n\nSummary body."}

    class FakeCopyPage:
        def locator(self, sel: str):
            cnt = 1 if "Copy" in sel else 0
            return SimpleNamespace(
                count=lambda: _async_val(cnt),
                first=SimpleNamespace(is_visible=lambda: _async_val(cnt > 0)),
                last=SimpleNamespace(click=lambda timeout=0: _async_val(None)),
            )

        async def evaluate(self, js: str, arg=None):
            if "querySelectorAll" in js:
                return True
            if "clipboard.readText" in js or "__nsCopiedText" in js:
                return copied["text"]
            return True

    text = await capture_via_copy_button(
        FakeCopyPage(), [".assistant-message"], ["button[aria-label*='Copy']"]
    )
    assert text == "## Copied Markdown\n\nSummary body."


def test_per_provider_profile_dir_is_isolated(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    assert get_ai_profile_dir(None) == tmp_path / "ai-profile"
    assert get_ai_profile_dir("duck-ai") == tmp_path / "ai-profiles" / "duck-ai"
    assert get_ai_profile_dir("gemini") == tmp_path / "ai-profiles" / "gemini"


async def test_target_closed_error_maps_to_browser_closed_error() -> None:
    assert is_target_closed_error(RuntimeError("Target page, context or browser has been closed"))
    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)

    class ClosedPage:
        url = "https://example.com"

        async def goto(self, *args, **kwargs):
            raise RuntimeError("Target page, context or browser has been closed")

    with pytest.raises(BrowserClosedError):
        await provider.create_chat(ClosedPage())


async def test_provider_raises_rate_limit_cooldown_and_quota_from_banner(
    temp_data_dir,
) -> None:
    """Banners inside limit REGIONS still raise (Round 1 region-scoped probe).

    Banner text arrives via the ``__nsLimitRegions`` probe contract
    (``summarizer.regions``) — never via page-wide innerText again."""
    from tests.fake_browser import FakePage

    cfg = parse_provider_config(None)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)

    cooldown_page = FakePage()
    cooldown_page.limit_regions = [
        {
            "selector": "[role='alert']",
            "text": "Rate limit reached. Please try again in 25 seconds.",
            "visible": True,
            "dialog": False,
        }
    ]
    cooldown_page.input_disabled = True
    with pytest.raises(RateLimitCooldownError) as excinfo:
        await provider._raise_if_quota_or_anomaly(cooldown_page)
    assert excinfo.value.cooldown_seconds == 25.0

    quota_page = FakePage()
    quota_page.limit_regions = [
        {
            "selector": "[role='alert']",
            "text": "You have reached your daily message limit (quota exceeded).",
            "visible": True,
            "dialog": False,
        }
    ]
    quota_page.input_disabled = True
    with pytest.raises(QuotaExhaustedError):
        await provider._raise_if_quota_or_anomaly(quota_page)


async def _async_val(val):
    return val
