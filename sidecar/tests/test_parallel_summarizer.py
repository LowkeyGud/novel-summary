"""Tests for PARALLEL summarization (``summarizer.parallel_tabs`` > 1).

The sequential batching machine keeps its frozen behavior (covered by
``test_batcher.py``); these tests pin the additive parallel path:

* N chat tabs run side by side, chapters dealt round-robin (ascending per
  lane, balanced share);
* every chapter still reaches a terminal SAVED/FAILED state and commits
  IMMEDIATELY (persistence order follows completion, not chapter order —
  exports stay ordered by ``chapter_index`` because the DB is the source);
* each tab keeps its OWN send-interval clock (per-tab ``guard_scope``);
* a run-level failure on any lane (circuit, CAPTCHA, login wall) cancels the
  siblings and pauses the job;
* the user's pause intent stops every lane cleanly without touching the job
  status (the runner owns that write);
* the chat-creation cooldown is deliberately bypassed between parallel tabs
  (the N chats are the run's opening move, not sequential churn).
"""

from __future__ import annotations

import asyncio
import re

import pytest

from contracts.entities import ScrapeStatus, SummaryStatus
from summarizer.batcher import deal_lanes, summarize_chapters
from summarizer.config import load_parallel_tabs
from summarizer.errors import CaptchaRequiredError, ResponseTimeoutError
from tests.fake_browser import FakeProvider, VirtualClock


@pytest.fixture()
def config():
    cfg = parse_config()
    cfg.timing.min_interval_seconds = 0  # no real waiting in tests
    return cfg


def parse_config():
    from summarizer.config import parse_provider_config

    return parse_provider_config(None)


@pytest.fixture()
def vclock():
    return VirtualClock()


@pytest.fixture(autouse=True)
def _clean_answer_cache():
    from summarizer.guard import AntiAbuseGuard

    AntiAbuseGuard.clear_answer_cache()
    yield
    AntiAbuseGuard.clear_answer_cache()


def make_guard(config, vclock):
    from summarizer.guard import AntiAbuseGuard

    return AntiAbuseGuard(
        config,
        None,
        clock=vclock,
        wall_clock=vclock,
        sleeper=vclock.virtual_sleeper(),
        jitter_sampler=lambda: 0.0,
    )


def chapter_text(n: int) -> str:
    return (
        f"Chapter {n} of the ledger begins at dawn. The hero walked north "
        f"through the valley of stone markers, crossed the river at the old "
        f"ford, and traded bread for gossip about the mountain pass. "
        f"Numbers scribbled on the shrine wall pointed toward the estate of "
        f"the grain magistrate, whose servants watched every traveller with "
        f"quiet suspicion this season."
    )


def ok_response(n: int) -> str:
    return (
        f"The protagonist travels north in chapter {n}, trades at the river "
        f"ford and follows shrine markings toward the grain magistrate's "
        f"estate, where watchful servants raise the stakes."
    )


def seed_chapters(repo, novel, count):
    from tests.test_batcher import seed_chapters as shared_seed

    return shared_seed(repo, novel, count)


class YieldingFakeProvider(FakeProvider):
    """FakeProvider with a yield point per send, so lanes genuinely interleave
    the way real Playwright pages do (deterministic round-robin in tests)."""

    async def send_message(self, page, text) -> None:
        await asyncio.sleep(0)  # one yield: lets sibling lanes make progress
        await super().send_message(page, text)


# ---------------------------------------------------------------------------
# Lane dealing
# ---------------------------------------------------------------------------


class _Idx:
    def __init__(self, i: int) -> None:
        self.chapter_index = i


def test_deal_lanes_round_robin_is_ascending_and_balanced():
    lanes = deal_lanes([_Idx(i) for i in range(1, 13)], 5)
    flat = [[ch.chapter_index for group in lane for ch in group] for lane in lanes]
    assert flat == [[1, 6, 11], [2, 7, 12], [3, 8], [4, 9], [5, 10]]
    for lane in flat:
        assert lane == sorted(lane)


def test_deal_lanes_keeps_group_size_cap():
    from summarizer.batcher import BATCH_SIZE

    lanes = deal_lanes([_Idx(i) for i in range(1, 48)], 4)
    for lane in lanes:
        for group in lane:
            assert len(group) <= BATCH_SIZE


def test_deal_lanes_more_tabs_than_chapters_never_crashes():
    lanes = deal_lanes([_Idx(i) for i in range(1, 4)], 10)
    non_empty = [lane for lane in lanes if lane]
    assert len(non_empty) == 3


# ---------------------------------------------------------------------------
# Parallel run behavior
# ---------------------------------------------------------------------------


async def test_parallel_run_saves_every_chapter(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/p1", title="P1")
    chapters = seed_chapters(repo, novel, 10)
    provider = YieldingFakeProvider(responses=[ok_response(i) for i in range(1, 11)])
    guard = make_guard(config, vclock)

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=3,
    )
    assert not result.paused
    assert result.saved == 10
    assert result.failed == 0
    assert result.parallel_tabs == 3
    # Three tabs → three chats (10 chapters, 3 lanes, one chat per lane).
    assert len(provider.created_pages) == 3
    assert len(provider.closed_pages) == 3
    # Every chapter persisted as SUMMARIZED regardless of completion order.
    stored = repo.get_chapters(novel.id)
    assert all(c.summary_status == SummaryStatus.SUMMARIZED for c in stored)
    assert [c.chapter_index for c in stored] == list(range(1, 11))


async def test_parallel_run_uses_more_chats_than_one_tab_would(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/p2", title="P2")
    chapters = seed_chapters(repo, novel, 10)
    single = YieldingFakeProvider(responses=[ok_response(i) for i in range(1, 11)])
    parallel = YieldingFakeProvider(responses=[ok_response(i) for i in range(1, 11)])
    guard = make_guard(config, vclock)

    await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=single, guard=guard,
        parallel_tabs=1,
    )
    await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=parallel, guard=guard,
        parallel_tabs=4,
    )
    # 10 chapters on one tab = 1 chat (a single group of 10); on 4 tabs = 4.
    assert len(single.created_pages) == 1
    assert len(parallel.created_pages) == 4


async def test_parallel_run_with_more_tabs_than_chapters_clamps(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/p3", title="P3")
    chapters = seed_chapters(repo, novel, 3)
    provider = YieldingFakeProvider(responses=[ok_response(i) for i in range(1, 4)])
    guard = make_guard(config, vclock)

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=15,
    )
    assert result.saved == 3
    # 3 chapters / 15 requested tabs → exactly 3 lanes do work.
    assert len(provider.created_pages) == 3


async def test_parallel_tab_failure_marks_only_that_chapter(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/p4", title="P4")
    chapters = seed_chapters(repo, novel, 8)

    class FailOneChapterProvider(YieldingFakeProvider):
        """Chapter 3's extraction times out on BOTH attempts (terminal FAILED);
        every other chapter answers normally. The prompt names the chapter, so
        the failure targets it precisely across interleaved lanes."""

        def __init__(self) -> None:
            super().__init__(responses=[])
            self._last_prompt_by_page: dict = {}

        async def send_message(self, page, text) -> None:
            self._last_prompt_by_page[id(page)] = text
            await super().send_message(page, text)

        async def wait_for_response(self, page, timeout_ms) -> str:
            self.waits.append(timeout_ms)
            prompt = self._last_prompt_by_page.get(id(page), "")
            match = re.search(r"Summarize chapter (\d+)", prompt) or re.search(
                r"Chapter: Chapter (\d+)", prompt
            )
            if match and int(match.group(1)) == 3:
                raise ResponseTimeoutError("no response")
            number = int(match.group(1)) if match else 1
            return ok_response(number)

    provider = FailOneChapterProvider()
    guard = make_guard(config, vclock)

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=2,
    )
    assert result.saved == 7
    assert result.failed == 1
    stored = {c.chapter_index: c for c in repo.get_chapters(novel.id)}
    assert stored[3].summary_status == SummaryStatus.FAILED
    assert all(
        stored[i].summary_status == SummaryStatus.SUMMARIZED
        for i in range(1, 9)
        if i != 3
    )


async def test_parallel_captcha_on_one_lane_pauses_and_cancels_siblings(repo, config, vclock, monkeypatch):
    import summarizer.batcher as batcher_mod

    # Zero the open stagger so all four tabs exist BEFORE the captcha fires —
    # deterministically reproducing the mid-run wall (with the real stagger a
    # fast-failing lane may be cancelled before its siblings open tabs).
    monkeypatch.setattr(batcher_mod, "PARALLEL_OPEN_STAGGER_SECONDS", 0)
    novel = repo.create_novel("https://example.com/novel/p5", title="P5")
    chapters = seed_chapters(repo, novel, 12)
    # Every response is a CAPTCHA wall — the first lane to hit one must stop
    # the whole run (human step required, never worked around).
    provider = YieldingFakeProvider(responses=[CaptchaRequiredError("CAPTCHA shown")])
    guard = make_guard(config, vclock)

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=4,
    )
    assert result.paused and result.circuit_paused
    # No chapter was saved; nothing half-processed survives.
    stored = repo.get_chapters(novel.id)
    assert all(c.summary_status == SummaryStatus.PENDING for c in stored)
    # Every lane's chat page was closed (cancel → finally cleanup).
    assert len(provider.closed_pages) == 4


async def test_parallel_should_stop_stops_all_lanes_cleanly(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/p6", title="P6")
    chapters = seed_chapters(repo, novel, 12)
    provider = YieldingFakeProvider(responses=[ok_response(i) for i in range(1, 13)])
    guard = make_guard(config, vclock)

    sent_counter = {"n": 0}

    def should_stop() -> bool:
        return sent_counter["n"] >= 3  # stop once 3 chapters have been sent

    original_send = provider.send_message

    async def counting_send(page, text):
        await original_send(page, text)
        sent_counter["n"] += 1

    provider.send_message = counting_send

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=3, should_stop=should_stop,
    )
    assert not result.paused  # the RUNNER owns the pause write, not the batcher
    assert result.saved < 12  # stopped early
    # Whatever was in flight when the stop landed is persisted; nothing is
    # left half-done (SAVED rows carry the full text).
    for chapter in repo.get_chapters(novel.id):
        if chapter.summary_status == SummaryStatus.SUMMARIZED:
            assert chapter.summary_text


async def test_parallel_tabs_bypass_chat_cooldown(repo, config, vclock):
    config.timing.cooldown_calls = 2
    config.timing.cooldown_seconds = 999  # would stall a sequential 4-chat run
    novel = repo.create_novel("https://example.com/novel/p7", title="P7")
    chapters = seed_chapters(repo, novel, 32)
    provider = YieldingFakeProvider(responses=[ok_response(i) for i in range(1, 33)])
    guard = make_guard(config, vclock)

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=4,
    )
    assert result.saved == 32
    assert guard.cooldowns_applied == 0  # deliberately bypassed in parallel mode


async def test_parallel_per_tab_send_spacing_is_independent(config, vclock):
    """Tab A's send never delays tab B (scoped interval clocks)."""
    config.timing.min_interval_seconds = 100
    guard = make_guard(config, vclock)
    await guard.before_send(scope="worker1")
    await guard.before_send(scope="worker2")  # no wait: different tab
    assert guard.sends_made == 2
    # The sequential global gate is unchanged (single clock).
    await guard.before_send()
    assert guard.sends_made == 3


async def test_parallel_run_persists_rich_html(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/p8", title="P8")
    chapters = seed_chapters(repo, novel, 4)

    class RichProvider(YieldingFakeProvider):
        async def capture_response_html(self, page) -> str:
            return "<p>Rich <strong>summary</strong><script>evil()</script></p>"

    provider = RichProvider(responses=[ok_response(i) for i in range(1, 5)])
    guard = make_guard(config, vclock)

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=2,
    )
    assert result.saved == 4
    for chapter in repo.get_chapters(novel.id):
        assert chapter.summary_html == "<p>Rich <strong>summary</strong></p>"


async def test_sequential_run_also_persists_rich_html(repo, config, vclock):
    """The rich capture is not parallel-specific — the frozen path has it too."""
    novel = repo.create_novel("https://example.com/novel/p9", title="P9")
    chapters = seed_chapters(repo, novel, 2)

    class RichProvider(YieldingFakeProvider):
        async def capture_response_html(self, page) -> str:
            return "<h3>Beat</h3><ul><li>one</li></ul>"

    provider = RichProvider(responses=[ok_response(i) for i in range(1, 3)])
    guard = make_guard(config, vclock)

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=1,
    )
    assert result.saved == 2
    for chapter in repo.get_chapters(novel.id):
        assert chapter.summary_html == "<h3>Beat</h3><ul><li>one</li></ul>"


async def test_rich_capture_failure_degrades_to_text_only(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/p10", title="P10")
    chapters = seed_chapters(repo, novel, 2)

    class BrokenProvider(YieldingFakeProvider):
        async def capture_response_html(self, page) -> str:
            raise RuntimeError("page closed")

    provider = BrokenProvider(responses=[ok_response(i) for i in range(1, 3)])
    guard = make_guard(config, vclock)

    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=1,
    )
    assert result.saved == 2  # capture failure is NOT a chapter failure
    for chapter in repo.get_chapters(novel.id):
        assert chapter.summary_status == SummaryStatus.SUMMARIZED
        assert chapter.summary_text  # plain text intact
        assert not chapter.summary_html


# ---------------------------------------------------------------------------
# Settings loading
# ---------------------------------------------------------------------------


def test_load_parallel_tabs_defaults_and_clamps(repo):
    assert load_parallel_tabs(repo) == 1  # missing setting
    repo.set_setting("summarizer.parallel_tabs", "5")
    assert load_parallel_tabs(repo) == 5
    repo.set_setting("summarizer.parallel_tabs", "99")
    assert load_parallel_tabs(repo) == 15  # clamped to the cap
    repo.set_setting("summarizer.parallel_tabs", "0")
    assert load_parallel_tabs(repo) == 1  # clamped to the floor
    repo.set_setting("summarizer.parallel_tabs", '"7"')  # JSON string, not int
    assert load_parallel_tabs(repo) == 1
    repo.set_setting("summarizer.parallel_tabs", "true")  # bool rejected
    assert load_parallel_tabs(repo) == 1
    repo.set_setting("summarizer.parallel_tabs", "not json")
    assert load_parallel_tabs(repo) == 1


def test_load_parallel_tabs_without_repo_is_one():
    assert load_parallel_tabs(None) == 1


# ---------------------------------------------------------------------------
# Responsive pause — in-flight chapters are interrupted, not waited out
# ---------------------------------------------------------------------------


async def test_pause_interrupts_in_flight_chapter_quickly(repo, config, vclock):
    """A pause arriving while a response is being waited on must take effect
    within ~STOP_POLL_SECONDS — not after the chapter's full timeout (the
    'pause button stuck with 15 tabs' bug: every lane waits at once)."""
    import time as _time

    novel = repo.create_novel("https://example.com/novel/p7", title="P7")
    chapters = seed_chapters(repo, novel, 2)

    started = asyncio.Event()

    class SlowProvider(FakeProvider):
        async def wait_for_response(self, page, timeout_ms):
            started.set()
            await asyncio.sleep(600)  # a response that never arrives

    provider = SlowProvider(responses=[ok_response(1)])
    guard = make_guard(config, vclock)

    stop_flag = {"v": False}

    def should_stop() -> bool:
        return stop_flag["v"]

    async def pause_soon():
        await started.wait()
        await asyncio.sleep(0.2)  # real time: let the wait settle in flight
        stop_flag["v"] = True

    pause_task = asyncio.ensure_future(pause_soon())
    t0 = _time.monotonic()
    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=1, should_stop=should_stop,
    )
    elapsed = _time.monotonic() - t0
    pause_task.cancel()

    assert not result.paused  # the runner owns the pause write
    assert result.outcomes == []  # nothing half-processed
    assert elapsed < 5.0  # NOT the 600 s in-flight wait
    # The interrupted chapter stays PENDING — resumable, never FAILED.
    chapter = repo.get_chapters(novel.id)[0]
    assert chapter.summary_status == SummaryStatus.PENDING


async def test_pause_interrupts_all_parallel_lanes_quickly(repo, config, vclock):
    """Same contract across N tabs: every lane's in-flight chapter is
    cancelled promptly and stays PENDING."""
    import time as _time

    novel = repo.create_novel("https://example.com/novel/p8", title="P8")
    chapters = seed_chapters(repo, novel, 6)

    started = asyncio.Event()

    class SlowProvider(FakeProvider):
        async def wait_for_response(self, page, timeout_ms):
            started.set()
            await asyncio.sleep(600)

    provider = SlowProvider(responses=[ok_response(i) for i in range(1, 7)])
    guard = make_guard(config, vclock)

    stop_flag = {"v": False}

    def should_stop() -> bool:
        return stop_flag["v"]

    async def pause_soon():
        await started.wait()
        await asyncio.sleep(0.2)
        stop_flag["v"] = True

    pause_task = asyncio.ensure_future(pause_soon())
    t0 = _time.monotonic()
    result = await summarize_chapters(
        chapters, repo=repo, novel_id=novel.id, provider=provider, guard=guard,
        parallel_tabs=3, should_stop=should_stop,
    )
    elapsed = _time.monotonic() - t0
    pause_task.cancel()

    assert not result.paused
    assert elapsed < 5.0
    statuses = [c.summary_status for c in repo.get_chapters(novel.id)]
    assert all(status == SummaryStatus.PENDING for status in statuses)
