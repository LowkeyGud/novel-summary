"""Tests for response completion detection + text extraction (B2).

Pure-python stability logic is tested with scripted readers on virtual time;
the browser-side race is tested through FakePage. A fixed sleep(N) is never
a completion signal anywhere — every test would catch one.
"""

from __future__ import annotations

import pytest

from summarizer.extractor import (
    DOM_QUIET_MS,
    PRIMARY_POLLING_MS,
    RESPONSE_TIMEOUT_MS,
    _build_primary_check_js,
    clean_response_text,
    poll_until_stable,
    wait_for_response_complete,
)
from summarizer.errors import ResponseTimeoutError
from tests.fake_browser import FakePage, VirtualClock


def scripted_reader(texts):
    """A read_text callable yielding scripted page texts (last one repeats)."""
    state = {"i": 0}

    async def read() -> str:
        i = min(state["i"], len(texts) - 1)
        state["i"] += 1
        return texts[i]

    return read


# ---------------------------------------------------------------------------
# clean_response_text — verbatim (frozen contract), transport noise only
# ---------------------------------------------------------------------------


def test_clean_response_text_trims_and_normalizes_newlines():
    assert clean_response_text("\r\n  hello \r\nworld \r\n") == "hello\nworld"


def test_clean_response_text_keeps_content_verbatim():
    raw = "**Bold** stays, *markdown untouched*, `code` too.\n\nLine 2."
    assert clean_response_text(raw) == raw.strip()


def test_clean_response_text_none_safe():
    assert clean_response_text(None) == ""


# ---------------------------------------------------------------------------
# poll_until_stable — the fallback signal
# ---------------------------------------------------------------------------


async def test_stability_reached_after_required_polls():
    vclock = VirtualClock()
    reader = scripted_reader(["", "draft text here", "final", "final", "final"])
    text = await poll_until_stable(
        reader, required_polls=3, poll_interval_s=0.5, timeout_s=30, clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "final"


async def test_stability_resets_when_text_changes():
    vclock = VirtualClock()
    # "a" appears twice (below the required 3); without the change reset the
    # streak would carry over and "b" would complete early.
    reader = scripted_reader(["a", "a", "b", "b", "b"])
    text = await poll_until_stable(
        reader, required_polls=3, poll_interval_s=0.5, timeout_s=30, clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "b"  # the change reset the streak


async def test_empty_readings_never_count_as_stable():
    vclock = VirtualClock()
    reader = scripted_reader(["", "", "", "text appears", "text appears", "text appears"])
    text = await poll_until_stable(
        reader, required_polls=3, poll_interval_s=0.5, timeout_s=30, clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "text appears"


async def test_stability_timeout_raises():
    vclock = VirtualClock()
    reader = scripted_reader(["never settles", "never settles 2", "never settles 3"])
    with pytest.raises(ResponseTimeoutError):
        await poll_until_stable(
            reader, required_polls=3, poll_interval_s=0.5, timeout_s=2.0, clock=vclock,
            sleeper=vclock.virtual_sleeper(),
        )


# ---------------------------------------------------------------------------
# wait_for_response_complete — the raced primary/fallback harness
# ---------------------------------------------------------------------------


async def test_stability_fallback_wins_when_primary_never_fires():
    vclock = VirtualClock()
    page = FakePage()
    page.primary_behavior = "never"
    page.current_text = "The assistant's final answer, stable across polls."

    text = await wait_for_response_complete(
        page,
        container_alternatives=[".assistant-message"],
        stop_alternatives=["button[aria-label*='Stop']"],
        required_polls=2,
        poll_interval_ms=10,
        timeout_ms=5000,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "The assistant's final answer, stable across polls."
    # The primary was actually attempted (observer install + predicate).
    assert any("__nsObserverInstalled" in js for js, _ in page.evaluate_calls)
    assert page.wait_for_function_calls  # primary predicate was awaited


async def test_primary_signal_wins_when_available():
    vclock = VirtualClock()
    page = FakePage()
    page.primary_behavior = "immediate"
    page.current_text = "Completed answer text delivered by the observer signal."

    text = await wait_for_response_complete(
        page,
        container_alternatives=[".assistant-message"],
        stop_alternatives=[],
        required_polls=3,
        poll_interval_ms=500,
        timeout_ms=180_000,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert "Completed answer" in text
    # Primary predicate polled at the documented cadence.
    assert page.wait_for_function_calls[0]["polling"] == PRIMARY_POLLING_MS


async def test_overall_timeout_raises_response_timeout():
    vclock = VirtualClock()
    page = FakePage()
    page.primary_behavior = "pend"  # never completes, never errors
    page.current_text = ""  # nothing ever renders

    with pytest.raises(ResponseTimeoutError):
        await wait_for_response_complete(
            page,
            container_alternatives=[".assistant-message"],
            stop_alternatives=[],
            required_polls=3,
            poll_interval_ms=500,
            timeout_ms=2000,
            clock=vclock,
            sleeper=vclock.virtual_sleeper(),
        )


async def test_streaming_text_resets_stability_until_finished():
    """A slowly streaming response does not complete early."""
    vclock = VirtualClock()
    page = FakePage()
    page.primary_behavior = "never"
    page.current_text = ""  # reader yields the live field

    class StreamPage(FakePage):
        polls = 0

        async def evaluate(self, js, arg=None):
            if "innerText" in js or "textContent" in js:
                StreamPage.polls += 1
                if StreamPage.polls <= 4:
                    self.current_text = f"partial {StreamPage.polls}"  # still streaming
                else:
                    self.current_text = "streaming has now finished completely done"
            return await super().evaluate(js, arg)

    page = StreamPage()
    text = await wait_for_response_complete(
        page,
        container_alternatives=[".assistant-message"],
        stop_alternatives=[],
        required_polls=3,
        poll_interval_ms=10,
        timeout_ms=10_000,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "streaming has now finished completely done"


async def test_confirmation_pass_rejects_text_that_still_grows():
    """A mid-stream stall wins the stability race — the confirmation window
    must catch the growth and keep waiting for the FULL response."""
    vclock = VirtualClock()
    page = FakePage()
    page.primary_behavior = "never"

    class GrowPage(FakePage):
        reads = 0
        texts = (
            ["short stalled version"] * 3  # stability wins on this...
            + ["short stalled version, now grown into the full final answer"]  # re-read: grew
            + ["short stalled version, now grown into the full final answer"] * 3  # restabilizes
            + ["short stalled version, now grown into the full final answer"]  # confirm re-read
        )

        async def evaluate(self, js, arg=None):
            if "innerText" in js or "textContent" in js:
                i = min(GrowPage.reads, len(GrowPage.texts) - 1)
                self.current_text = GrowPage.texts[i]
                GrowPage.reads += 1
            return await super().evaluate(js, arg)

    text = await wait_for_response_complete(
        GrowPage(),
        container_alternatives=[".assistant-message"],
        stop_alternatives=["button[aria-label*='Stop']"],
        required_polls=3,
        poll_interval_ms=10,
        timeout_ms=60_000,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text.endswith("the full final answer")  # NOT the stalled prefix


async def test_stability_never_accepts_while_stop_button_is_up():
    """The fallback signal must hold while a visible stop button says the
    site is still generating — even with byte-identical text."""
    vclock = VirtualClock()

    class StopUpPage(FakePage):
        gate_polls = 0

        async def evaluate(self, js, arg=None):
            if "__nsObserverInstalled" in js:
                return await super().evaluate(js, arg)
            if "getClientRects" in js:  # the stop-visibility probe
                StopUpPage.gate_polls += 1
                return StopUpPage.gate_polls <= 4  # up for the first probes
            return await super().evaluate(js, arg)

    page = StopUpPage()
    page.primary_behavior = "never"
    page.current_text = "identical text while the model keeps writing"

    text = await wait_for_response_complete(
        page,
        container_alternatives=[".assistant-message"],
        stop_alternatives=["button[aria-label*='Stop']"],
        required_polls=2,
        poll_interval_ms=10,
        timeout_ms=60_000,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "identical text while the model keeps writing"
    # The gate was actually consulted and held long enough to reset the
    # stability streak at least once (4 holds + fresh streak > raw polls).
    assert StopUpPage.gate_polls >= 5


async def test_stalled_stream_completes_via_grace_instead_of_timing_out():
    """The reported bug: the answer is complete on screen but the site never
    clears its stop indicator (dropped stream / hung final event). The wait
    must accept the frozen text after the stall grace, not burn 180 s."""
    vclock = VirtualClock()

    class HungStreamPage(FakePage):
        async def evaluate(self, js, arg=None):
            if "getClientRects" in js:  # stop indicator: visible FOREVER
                return True
            return await super().evaluate(js, arg)

    page = HungStreamPage()
    page.primary_behavior = "pend"
    page.current_text = "The complete chapter summary, already fully rendered."

    text = await wait_for_response_complete(
        page,
        container_alternatives=[".assistant-message"],
        stop_alternatives=["button[aria-label*='Stop']"],
        required_polls=3,
        poll_interval_ms=500,
        timeout_ms=180_000,
        stall_grace_s=20.0,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "The complete chapter summary, already fully rendered."
    # Accepted at the grace window, nowhere near the 3-minute timeout.
    assert vclock.now <= 25


async def test_volatile_container_chrome_does_not_block_completion():
    """A blinking caret / live timer inside the container changes innerText
    every poll; the content-only fingerprint still stabilizes and completes."""
    vclock = VirtualClock()

    class VolatileChromePage(FakePage):
        reads = 0

        async def evaluate(self, js, arg=None):
            if "getClientRects" in js:
                return False
            if "innerText" in js or "textContent" in js:
                VolatileChromePage.reads += 1
                caret = "\u200b" if VolatileChromePage.reads % 2 else ""
                return {
                    "text": f"stable answer{caret} Thinking for {VolatileChromePage.reads}s",
                    "content": "stable answer",
                }
            return await super().evaluate(js, arg)

    page = VolatileChromePage()
    page.primary_behavior = "never"

    text = await wait_for_response_complete(
        page,
        container_alternatives=[".assistant-message"],
        stop_alternatives=[],
        required_polls=3,
        poll_interval_ms=10,
        timeout_ms=5000,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert "stable answer" in text


async def test_thinking_pause_with_live_stop_control_keeps_waiting():
    """Round 1: a mid-answer reasoning/"thinking" pause (text frozen ~3 s
    while the stop/stop-generating control is still up) must NOT be accepted
    as done — the wait keeps going and saves the FULL resumed answer."""
    vclock = VirtualClock()

    class ThinkingPage(FakePage):
        async def evaluate(self, js, arg=None):
            if "getClientRects" in js:
                # Stop control up during the thinking pause, gone after.
                return vclock.now < 6.0
            if "innerText" in js or "textContent" in js:
                if vclock.now < 2.0:
                    page.current_text = ""
                elif vclock.now < 5.0:
                    page.current_text = "part one"  # thinking pause: frozen
                else:
                    page.current_text = "part one part two"  # stream resumed
            return await super().evaluate(js, arg)

    page = ThinkingPage()
    page.primary_behavior = "pend"  # observer signal never fires

    text = await wait_for_response_complete(
        page,
        container_alternatives=[".assistant-message"],
        stop_alternatives=["button[aria-label*='Stop']"],
        required_polls=3,
        poll_interval_ms=500,
        timeout_ms=30_000,
        clock=vclock,
        sleeper=vclock.virtual_sleeper(),
    )
    assert text == "part one part two"
    # Accepted only after the stream resumed (t=5) plus stability polls.
    assert vclock.now >= 5.0


# ---------------------------------------------------------------------------
# Generated JS shape (site-agnostic, selectors JSON-embedded)
# ---------------------------------------------------------------------------


def test_primary_check_js_embeds_selectors_and_quiet_window():
    js = _build_primary_check_js(
        ["[data-message-author-role='assistant']", ".assistant-message"],
        ["button[aria-label*='Stop']"],
    )
    import json

    assert json.dumps("[data-message-author-role='assistant']") in js
    assert json.dumps(".assistant-message") in js
    assert json.dumps("button[aria-label*='Stop']") in js
    assert str(DOM_QUIET_MS) in js
    # Visibility via getClientRects/computed style — offsetParent is null for
    # position:fixed composers, which read a generating page as "finished".
    assert "getClientRects" in js
    assert "getComputedStyle" in js
    assert "offsetParent" not in js
    assert "querySelectorAll" in js  # takes the LAST response container


def test_stop_visible_js_uses_layout_aware_visibility():
    from summarizer.extractor import _STOP_VISIBLE_JS

    assert "getClientRects" in _STOP_VISIBLE_JS
    assert "getComputedStyle" in _STOP_VISIBLE_JS
    assert "offsetParent" not in _STOP_VISIBLE_JS


def test_defaults_match_documented_constants():
    assert RESPONSE_TIMEOUT_MS == 180_000
    assert PRIMARY_POLLING_MS == 250


# ---------------------------------------------------------------------------
# Response cleaner (B4) — sr-only headings / status / action bars
# ---------------------------------------------------------------------------


def _cleaner_in_jsdom(html: str, selectors: list[str]) -> dict:
    """Run the REAL cleaner JS against a jsdom document (no browser)."""
    import json
    import os
    import shutil
    import subprocess
    from pathlib import Path

    from summarizer.extractor import _CLEAN_RESPONSE_JS

    node = shutil.which("node")
    node_modules = Path(__file__).resolve().parents[2] / "frontend" / "node_modules"
    if not node or not (node_modules / "jsdom" / "package.json").is_file():
        pytest.skip("node + jsdom unavailable")

    source = "(" + _CLEAN_RESPONSE_JS + ")"
    script = (
        "const { JSDOM } = require('jsdom');\n"
        f"const dom = new JSDOM({json.dumps(html)}, {{ runScripts: 'outside-only' }});\n"
        f"const fn = dom.window.eval({json.dumps(source)});\n"
        f"process.stdout.write(JSON.stringify(fn({json.dumps(selectors)})));\n"
    )
    env = dict(os.environ, NODE_PATH=str(node_modules))
    proc = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, env=env, timeout=30
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_response_cleaner_strips_site_chrome():
    html = (
        '<div data-activeresponse="false" id="x-assistant-message-0-1">'
        '<h3 style="clip:rect(0px,0px,0px,0px);clip-path:inset(50%);'
        'width:1px;height:1px;position:absolute;overflow:hidden">Duck.ai said</h3>'
        '<div class="body"><p>The hero crossed the river at dawn.</p>'
        "<p>Then it rained.</p></div>"
        '<div aria-live="polite"><span>Generating response</span></div>'
        '<div data-message-actions="true">'
        '<button aria-label="Copy to clipboard">Copy</button></div>'
        "</div>"
    )
    out = _cleaner_in_jsdom(html, ["[data-activeresponse]"])
    assert "Duck.ai said" not in out["text"]
    assert "Generating response" not in out["text"]
    assert "Copy" not in out["text"]
    assert out["text"].startswith("The hero crossed the river at dawn.")
    assert "Then it rained." in out["text"]
    assert "Duck.ai said" not in out["html"]
    assert "data-message-actions" not in out["html"]
    assert out["content"] == out["text"]


def test_response_cleaner_keeps_an_answer_inside_a_live_region():
    html = (
        "<div data-activeresponse>"
        '<div aria-live="polite"><p>Answer inside a live region.</p></div>'
        "</div>"
    )
    out = _cleaner_in_jsdom(html, ["[data-activeresponse]"])
    assert "Answer inside a live region." in out["text"]
    assert "aria-live" not in out["html"]


def test_response_cleaner_js_has_the_right_guards():
    from summarizer.extractor import _CLEAN_RESPONSE_JS

    assert "data-message-actions" in _CLEAN_RESPONSE_JS
    assert "aria-live" in _CLEAN_RESPONSE_JS
    assert "removeAttribute('aria-live')" in _CLEAN_RESPONSE_JS
    assert "inset(50%)" in _CLEAN_RESPONSE_JS
    assert "Generating response".lower() in _CLEAN_RESPONSE_JS.lower()
