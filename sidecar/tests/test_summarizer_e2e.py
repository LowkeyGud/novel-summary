"""Phase 4-B — summarizer END-TO-END against the recorded chat-page fixtures.

Proves the whole pipeline works without a live AI site: the REAL
``summarizer.batcher.summarize_range`` drives the REAL
``GenericChatProvider`` (configured selectors, no fakes) against a mock
Playwright page whose DOM is the recorded chat-page HTML
(``tests/fixtures/chat_page/``), served by node + jsdom
(``tests/js_chat_site.cjs``). Only the BROWSER is mocked; the batching
state machine, the anti-abuse guard, the extractor's completion detection
and the repository writes are the production code.

Recorded page states (one exchange, three moments of the same conversation):

* ``chat_page_input.html``      — fresh chat: textarea, send button, new-chat
                                  link, user avatar, no messages.
* ``chat_page_streaming.html``  — mid-stream: user bubble + assistant
                                  container with a partial answer, stop
                                  button visible, send hidden.
* ``chat_page_finished.html``   — finished: full answer text, stop gone,
                                  send back. Its text is verbatim response
                                  #1 of ``responses.json``.

Assertions:
* 3 chapters -> 3 SAVED summaries in ONE chat (one page, one goto, no
  re-creation between chapters — the group stays under BATCH_SIZE).
* Completion detected by the DOM-mutation observer: every chapter resolved
  through ``page.wait_for_function`` (the REAL quiet-window predicate run
  verbatim in jsdom) after the recorded 1200 ms DOM-quiet window, and the
  text-stability fallback could not possibly have won (it needs
  ``required_polls`` consecutive reads; the run performs far fewer).
* Summaries persisted VERBATIM through the real validator + repository.

Requires node on PATH and the jsdom dev dependency of the frontend
(``pnpm --dir frontend install``); the module skips otherwise.
"""

from __future__ import annotations

import time

import pytest

from contracts.entities import JobStatus, OutputMode, ScrapeStatus, SummaryStatus
from summarizer.batcher import summarize_range
from summarizer.config import parse_provider_config
from summarizer.extractor import DOM_QUIET_MS
from summarizer.providers.generic_chat import GenericChatProvider
from tests.fake_browser import FakeContext, VirtualClock
from tests.fixture_page import ChatSiteRunner, FixtureChatPage, chat_site_available, load_responses

pytestmark = pytest.mark.skipif(
    not chat_site_available(), reason="node + jsdom (frontend dev deps) not available"
)

PROVIDER_URL = "https://user-ai-site.example.com"  # the frozen default provider url
CHAPTER_COUNT = 3


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def chapter_text(n: int) -> str:
    """Distinct, marker-free chapter body (~400 chars) for chapter n."""
    return (
        f"The caravan rolled through chapter {n}'s valley before sunrise, "
        f"past the shrine of the stone markers and down to the ford, where "
        f"the ferryman asked for coin and news in equal measure. By dusk the "
        f"travellers reached the granary road, and the watchtowers of the "
        f"magistrate's district rose above the mist. Every gate along the "
        f"route had its own ledger of arrivals, and every ledger its own "
        f"quiet keeper who wrote the day's strangers down without a word."
    )


def make_guard(config, vclock, repo):
    """Real AntiAbuseGuard on virtual time — zero real waiting, real rules."""
    from summarizer.guard import AntiAbuseGuard

    return AntiAbuseGuard(
        config,
        repo,
        clock=vclock,
        wall_clock=vclock,
        sleeper=vclock.virtual_sleeper(),
        jitter_sampler=lambda: 0.0,
    )


@pytest.fixture(autouse=True)
def _clean_answer_cache():
    """The answer cache is process-global — tests must not see each other's
    cached responses (identical fixture texts would otherwise hit it)."""
    from summarizer.guard import AntiAbuseGuard

    AntiAbuseGuard.clear_answer_cache()
    yield
    AntiAbuseGuard.clear_answer_cache()


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """The E2E claim is 'works WITHOUT a live AI site' — assert it: any TCP
    connect attempt OUTSIDE the local machine fails the test. Loopback
    connects stay allowed because Windows asyncio's internal self-pipe
    (socket.socketpair) is implemented as a 127.0.0.1 TCP connection — that
    is process plumbing, not network access. The node chat site is driven
    through stdin/stdout pipes; SQLite is file I/O; nothing else dials."""
    import socket

    real_connect = socket.socket.connect

    def _guard(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else address
        if host in ("127.0.0.1", "::1", "localhost"):
            return real_connect(self, address, *args, **kwargs)
        raise AssertionError(f"external network access attempted to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", _guard)
    monkeypatch.setattr(socket, "create_connection", _guard)


@pytest.fixture()
def config():
    cfg = parse_provider_config(None)  # the frozen default selectors/timing
    # The observer-vs-fallback race must be decided by the OBSERVER: 50
    # stability polls would need ~25 s of real 500 ms polling before the
    # fallback could win; the whole run finishes far faster (virtual-time
    # streaming). The 3-poll default stays covered by test_batcher/test_extractor.
    cfg.timing.response_stability_polls = 50
    return cfg


@pytest.fixture()
def seeded_repo(repo):
    novel = repo.create_novel("https://example.com/novel/e2e-fixture", title="Fixture Novel")
    for idx in range(1, CHAPTER_COUNT + 1):
        repo.upsert_chapter(novel.id, idx, title=f"Chapter {idx}", cleaned_text=chapter_text(idx))
        repo.update_chapter_scrape_status(novel.id, idx, ScrapeStatus.SCRAPED)
    job = repo.create_job(novel.id, 1, CHAPTER_COUNT, OutputMode.SUMMARY)
    return repo, novel, job


async def _run_summarize_range(repo, novel, job, config):
    """Start the recorded chat site, drive the REAL pipeline over it."""
    from summarizer.prompts import DEFAULT_TEMPLATE

    runner = ChatSiteRunner()
    page = FixtureChatPage(runner)
    runner.start()
    try:
        state = await runner.init(url=PROVIDER_URL)
        vclock = VirtualClock()
        provider = GenericChatProvider(config)
        guard = make_guard(config, vclock, repo)
        context = FakeContext(pages=[page])  # the ONE page the run may open
        started = time.monotonic()
        result = await summarize_range(
            repo,
            novel.id,
            job.id,
            1,
            CHAPTER_COUNT,
            config=config,
            provider=provider,
            guard=guard,
            context=context,
            prompt_template=DEFAULT_TEMPLATE,
        )
        elapsed_s = time.monotonic() - started
        snapshot = await page.runner.request("snapshot")  # before the site stops
        return page, state, context, result, elapsed_s, snapshot
    finally:
        runner.stop()


# ---------------------------------------------------------------------------
# The E2E run
# ---------------------------------------------------------------------------


async def test_three_chapters_summarized_in_one_chat_via_dom_observer(seeded_repo, config):
    """3 chapters -> 3 summaries in ONE chat, completion detected by the
    DOM-mutation observer, without any live AI site or network."""
    repo, novel, job = seeded_repo
    responses = load_responses()

    page, state, context, result, elapsed_s, snapshot = await _run_summarize_range(
        repo, novel, job, config
    )

    # --- the recorded finished moment really holds response #1 -----------
    assert state["finished_text"] == responses[0]

    # --- 3 chapters, all SAVED, none failed, no pause --------------------
    assert result.chapters_total == CHAPTER_COUNT
    assert result.saved == CHAPTER_COUNT
    assert result.failed == 0
    assert result.groups_total == 1
    assert result.groups_processed == 1  # ONE group -> ONE chat
    assert not result.paused
    assert [o.status for o in result.outcomes] == ["SAVED"] * CHAPTER_COUNT
    assert all(o.attempts == 1 for o in result.outcomes)  # no resend needed

    # --- persisted VERBATIM through validator + repository ---------------
    chapters = repo.get_chapters(novel.id)
    assert all(c.summary_status == SummaryStatus.SUMMARIZED for c in chapters)
    for idx, chapter in enumerate(chapters):
        assert chapter.summary_text == responses[idx]

    # --- ONE chat: one page opened, one navigation, no re-creation -------
    assert len(context.opened) == 1 and context.opened[0] is page
    assert page.goto_urls == [PROVIDER_URL]
    assert snapshot["exchanges"] == CHAPTER_COUNT  # 3 prompts answered in-page
    assert snapshot["assistants"] == CHAPTER_COUNT
    # The job log says it too: exactly one "chat opened" line for 1-3.
    chat_logs = [
        entry.message
        for entry in repo.list_job_logs(job.id, limit=100)
        if entry.message.startswith("chat opened")
    ]
    assert chat_logs == [f"chat opened for chapters 1-{CHAPTER_COUNT} (group 1/1)"]

    # --- completion detected by the DOM-mutation observer -----------------
    assert len(page.wait_results) == CHAPTER_COUNT
    for wait in page.wait_results:
        assert wait["resolved"] is True
        # The REAL predicate's quiet gate: completion only after DOM_QUIET_MS
        # without a mutation (streaming stamps every chunk; the finish stamp
        # is the last one) — and there WAS a mutation stamp to measure.
        assert wait["last_mutation"] > 0
        assert wait["quiet_ms"] >= DOM_QUIET_MS
        assert wait["final_now"] >= wait["last_mutation"] + DOM_QUIET_MS

    # The text-stability fallback could NOT have decided anything: it needs
    # `required_polls` (=50) consecutive identical reads, but the whole run
    # performed fewer evaluate round trips than that (3 x install + a
    # handful of reads) — so every chapter's winner was wait_for_function.
    evaluate_ops = page.runner.ops.count("evaluate")
    assert 0 < evaluate_ops < config.timing.response_stability_polls

    # Sanity: the run is fast because time is virtual (streaming + the real
    # 1200 ms quiet windows run in milliseconds of real time).
    assert elapsed_s < 60

    # --- the job row reflects a clean SUMMARIZING run ----------------------
    assert repo.get_job(job.id).status == JobStatus.SUMMARIZING


async def test_recorded_page_states_match_seeded_selectors(config):
    """The mock page serves the recorded fixtures through the SAME selector
    surface the provider reads: input state (no stop button, avatar visible),
    then a submitted prompt flips it to the recorded streaming state."""
    from summarizer.providers.generic_chat import GenericChatProvider

    runner = ChatSiteRunner()
    page = FixtureChatPage(runner)
    runner.start()
    try:
        await runner.init(url=PROVIDER_URL)
        provider = GenericChatProvider(config)

        await provider.create_chat(page)
        assert page.goto_urls == [PROVIDER_URL]

        # Input state: composer ready, no conversation yet, logged in.
        assert await page.locator("textarea").count() == 1
        assert await page.locator("button[type='submit']").count() == 1
        assert await page.locator("button[aria-label*='Stop']").count() == 0
        assert await page.locator(".user-avatar").first.is_visible() is True

        # Submit one prompt: the live DOM enters the recorded streaming state.
        await provider.send_message(page, "Please summarize chapter 1.")
        snapshot = await page.runner.request("snapshot")
        assert snapshot["exchanges"] == 1
        assert await page.locator("button[aria-label*='Stop']").count() == 1
        assert await page.locator("button[aria-label*='Stop']").first.is_visible() is True
        assert await page.locator("[data-message-author-role='assistant']").count() == 1

        # Wall detection reads page content and must find none.
        html = await page.content()
        assert "captcha" not in html.lower()
    finally:
        runner.stop()
