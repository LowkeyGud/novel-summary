"""Tests for the batching state machine (B2) — a literal transcription of
contracts/batching-state-machine.md driven through mock providers and the
real Repository. All time is virtual.
"""

from __future__ import annotations

import pytest

from contracts.entities import JobStatus, OutputMode, ScrapeStatus, SummaryStatus
from summarizer.batcher import (
    BATCH_SIZE,
    chunk_groups,
    collect_summarizable_chapters,
    summarize_chapters,
    summarize_range,
)
from summarizer.config import parse_provider_config
from summarizer.errors import EmptyResponseError, ResponseTimeoutError
from tests.fake_browser import FakeProvider, VirtualClock


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def config():
    return parse_provider_config(None)


@pytest.fixture()
def vclock():
    return VirtualClock()


@pytest.fixture(autouse=True)
def _clean_answer_cache():
    """The answer cache is process-global — tests must not see each other's
    cached responses (identical fixture texts would otherwise hit it)."""
    from summarizer.guard import AntiAbuseGuard

    AntiAbuseGuard.clear_answer_cache()
    yield
    AntiAbuseGuard.clear_answer_cache()


def make_guard(config, vclock, repo=None, **overrides):
    from summarizer.guard import AntiAbuseGuard

    if overrides.get("daily_quota") is not None:
        config.timing.daily_quota = overrides["daily_quota"]
    if overrides.get("cooldown_calls") is not None:
        config.timing.cooldown_calls = overrides["cooldown_calls"]
    if overrides.get("cooldown_seconds") is not None:
        config.timing.cooldown_seconds = overrides["cooldown_seconds"]
    return AntiAbuseGuard(
        config,
        repo,
        clock=vclock,
        wall_clock=vclock,
        sleeper=vclock.virtual_sleeper(),
        jitter_sampler=lambda: 0.0,
    )


def chapter_text(n: int) -> str:
    """Distinct, marker-free chapter text (~400 chars)."""
    return (
        f"Chapter {n} of the ledger begins at dawn. The hero walked north "
        f"through the valley of stone markers, crossed the river at the old "
        f"ford, and traded bread for gossip about the mountain pass. "
        f"Numbers scribbled on the shrine wall pointed toward the estate of "
        f"the grain magistrate, whose servants watched every traveller with "
        f"quiet suspicion this season."
    )


def ok_response(n: int) -> str:
    """A valid summary for chapter n: >80 chars, <2000, no error markers,
    never echoes the chapter text."""
    return (
        f"The protagonist travels north in chapter {n}, trades at the river "
        f"ford and follows shrine markings toward the grain magistrate's "
        f"estate, where watchful servants raise the stakes."
    )


def seed_chapters(repo, novel, count, *, start_index=1):
    chapters = []
    for i in range(start_index, start_index + count):
        chapter = repo.upsert_chapter(novel.id, i, title=f"Chapter {i}", cleaned_text=chapter_text(i))
        repo.update_chapter_scrape_status(novel.id, i, ScrapeStatus.SCRAPED)
        chapters.append(chapter)
    return chapters


async def run(repo, novel, chapters, provider, guard, *, job=None, **kw):
    return await summarize_chapters(
        chapters,
        repo=repo,
        novel_id=novel.id,
        job_id=job.id if job else None,
        provider=provider,
        guard=guard,
        **kw,
    )


# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------


def test_group_size_hard_limit():
    assert BATCH_SIZE == 10
    assert [len(g) for g in chunk_groups(list(range(10)))] == [10]
    assert [len(g) for g in chunk_groups(list(range(11)))] == [10, 1]
    assert [len(g) for g in chunk_groups(list(range(25)))] == [10, 10, 5]


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


async def test_ten_chapters_produce_ten_summaries_in_one_batch(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b1", title="B1")
    chapters = seed_chapters(repo, novel, 10)
    provider = FakeProvider(responses=[ok_response(i) for i in range(1, 11)])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.chapters_total == 10
    assert result.saved == 10
    assert result.failed == 0
    assert result.groups_total == 1
    assert result.groups_processed == 1
    assert len(provider.created_pages) == 1  # one chat for the whole group
    assert len(provider.closed_pages) == 1
    assert not result.paused

    rows = repo.get_chapters(novel.id)
    assert all(c.summary_status == SummaryStatus.SUMMARIZED for c in rows)
    assert all(c.summarized_at for c in rows)


async def test_new_chat_created_for_each_group(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b2", title="B2")
    chapters = seed_chapters(repo, novel, 25)
    provider = FakeProvider(responses=[ok_response(i) for i in range(1, 26)])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.groups_total == 3
    assert len(provider.created_pages) == 3  # one chat per group, never reused
    assert len(provider.closed_pages) == 3
    assert result.saved == 25


async def test_cooldown_applies_between_groups_only(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b3", title="B3")
    chapters = seed_chapters(repo, novel, 30)
    provider = FakeProvider(responses=[ok_response(i) for i in range(1, 31)])
    guard = make_guard(config, vclock, cooldown_calls=2, cooldown_seconds=180)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.groups_processed == 3
    assert guard.cooldowns_applied == 1  # before chat 3 only
    # Virtual time = 28 send-interval waits (30 sends; the first send of
    # group 3 needs no wait — the fresh 180s cooldown already covers the
    # interval) + one 180s cooldown.
    assert vclock.now == pytest.approx(28 * 20.0 + 180.0)


async def test_min_interval_gates_every_send_globally(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b4", title="B4")
    chapters = seed_chapters(repo, novel, 3)
    provider = FakeProvider(responses=[ok_response(i) for i in (1, 2, 3)])
    guard = make_guard(config, vclock)  # 20s interval, jitter 0

    await run(repo, novel, chapters, provider, guard)

    # 3 sends: first at t=0, next two after 20s virtual waits each.
    assert vclock.now == pytest.approx(40.0)
    assert guard.sends_made == 3


# ---------------------------------------------------------------------------
# Per-chapter failure semantics
# ---------------------------------------------------------------------------


async def test_failure_on_chapter_five_does_not_block_the_batch(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b5", title="B5")
    chapters = seed_chapters(repo, novel, 10)
    responses = [ok_response(i) for i in (1, 2, 3, 4)] + [
        ResponseTimeoutError("no completion signal"),
        ResponseTimeoutError("no completion signal"),  # retry also fails
    ] + [ok_response(i) for i in (6, 7, 8, 9, 10)]
    provider = FakeProvider(responses=responses)
    guard = make_guard(config, vclock)
    job = repo.create_job(novel.id, 1, 10, OutputMode.SUMMARY)

    result = await run(repo, novel, chapters, provider, guard, job=job)

    assert result.saved == 9
    assert result.failed == 1
    assert not result.paused  # a single failed chapter never stops the run
    failed = [o for o in result.outcomes if o.status == "FAILED"]
    assert [o.chapter_index for o in failed] == [5]
    assert failed[0].error_code == "EXTRACT_TIMEOUT"
    assert failed[0].stable_code == "timeout"

    row = repo.get_chapters(novel.id, start=5, end=5)[0]
    assert row.summary_status == SummaryStatus.FAILED
    assert row.error_code == "EXTRACT_TIMEOUT"
    assert row.error_message.startswith("timeout:")

    logs = [log.message for log in repo.list_job_logs(job.id)]
    assert any("chapter 5 failed" in m and "EXTRACT_TIMEOUT" in m for m in logs)
    # The batch continued: chapter 6 was processed after the failure.
    assert any("chat closed" in m for m in logs)


async def test_selectors_stale_maps_to_frozen_chapter_code(repo, config, vclock):
    """A redesign mid-run: stable code preserved in the message, frozen code
    in the row, batch continues until the circuit trips."""
    from summarizer.errors import SelectorsStaleError

    novel = repo.create_novel("https://example.com/novel/b5b", title="B5b")
    chapters = seed_chapters(repo, novel, 4)
    stale = SelectorsStaleError("no configured 'input' selector matched")
    provider = FakeProvider(
        responses=[ok_response(1)] + [stale] * 2 + [ok_response(3), ok_response(4)]
    )
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.saved == 3  # chapters 1, 3 and 4 — the batch continued
    assert result.failed == 1
    failed = result.outcomes[1]
    assert failed.status == "FAILED"
    assert failed.error_code == "EXTRACT_TIMEOUT"  # frozen vocabulary
    assert failed.stable_code == "selectors_stale"
    row = repo.get_chapters(novel.id, start=2, end=2)[0]
    assert row.error_code == "EXTRACT_TIMEOUT"
    assert row.error_message.startswith("selectors_stale:")


async def test_single_retry_in_same_chat(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b6", title="B6")
    chapters = seed_chapters(repo, novel, 1)
    provider = FakeProvider(responses=["too short", ok_response(1)])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.saved == 1
    outcome = result.outcomes[0]
    assert outcome.attempts == 2
    assert len(provider.sent) == 2  # one corrective retry, same chat
    # Phase 4: the retry is a CORRECTIVE follow-up, not a blind resend.
    assert "rejected by the summary validator" in provider.sent[1][1]
    assert provider.sent[0][1] != provider.sent[1][1]


async def test_second_failure_is_terminal(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b7", title="B7")
    chapters = seed_chapters(repo, novel, 1)
    provider = FakeProvider(responses=["", "  "])  # empty extraction twice
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.failed == 1
    # Phase 4 default: one try + summarizer.quality_retries (2) corrections.
    assert len(provider.sent) == 3
    row = repo.get_chapters(novel.id)[0]
    assert row.summary_status == SummaryStatus.FAILED
    assert row.error_code == "EXTRACT_EMPTY"
    assert row.summary_text == ""


async def test_forced_refresh_failure_preserves_summarized_status_and_text(repo, config, vclock):
    """Reader forced refresh of an already-SUMMARIZED chapter: a failed
    retry must keep the previous summary AND its SUMMARIZED status — the
    outcome counts as failed, but the good chapter is never demoted."""
    novel = repo.create_novel("https://example.com/novel/forced1", title="Forced")
    seed_chapters(repo, novel, 1)
    repo.update_chapter_summary(
        novel.id, 1, "Previous good summary text.", summary_html="<p>Previous good</p>"
    )
    chapters = repo.get_chapters(novel.id, start=1, end=1)
    assert chapters[0].summary_status == SummaryStatus.SUMMARIZED

    provider = FakeProvider(responses=["", "  "])  # empty extraction on every try
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.failed == 1
    row = repo.get_chapter(novel.id, 1)
    assert row.summary_status == SummaryStatus.SUMMARIZED
    assert row.summary_text == "Previous good summary text."
    assert row.summary_html == "<p>Previous good</p>"


async def test_echo_of_chapter_text_fails_validation(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b8", title="B8")
    chapters = seed_chapters(repo, novel, 1)
    echo = chapters[0].cleaned_text  # the AI parroting the input back
    provider = FakeProvider(responses=[echo, echo])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.failed == 1
    assert result.outcomes[0].error_code == "VALIDATION_ERROR_MARKER"
    row = repo.get_chapters(novel.id)[0]
    assert row.error_code == "VALIDATION_ERROR_MARKER"


async def test_too_long_summary_fails_length_validation(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b9", title="B9")
    chapters = seed_chapters(repo, novel, 1)
    huge = "Long winded answer. " * 150  # 3000 chars > 2000 bound
    provider = FakeProvider(responses=[huge, huge])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.failed == 1
    assert result.outcomes[0].error_code == "VALIDATION_LENGTH"


# ---------------------------------------------------------------------------
# Answer cache
# ---------------------------------------------------------------------------


async def test_identical_prompt_never_reaches_site_twice(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b10", title="B10")
    same_text = chapter_text(1)
    # No titles: the prompt is then byte-identical for both chapters.
    c1 = repo.upsert_chapter(novel.id, 1, cleaned_text=same_text)
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    c2 = repo.upsert_chapter(novel.id, 2, cleaned_text=same_text)
    repo.update_chapter_scrape_status(novel.id, 2, ScrapeStatus.SCRAPED)
    provider = FakeProvider(responses=[ok_response(1), ok_response(2)])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, [c1, c2], provider, guard)

    assert result.saved == 2
    # Phase 4 prompts name their chapter, so identical chapter text no longer
    # yields byte-identical prompts: every chapter gets its own answer instead
    # of silently reusing the other chapter's summary.
    assert len(provider.sent) == 2
    assert provider.sent[0][1] != provider.sent[1][1]
    assert result.outcomes[0].summary_text == ok_response(1)
    assert result.outcomes[1].summary_text == ok_response(2)


# ---------------------------------------------------------------------------
# Run-level pauses (quota / circuit)
# ---------------------------------------------------------------------------


async def test_quota_removed_runs_never_pause(repo, config, vclock):
    # The daily quota was REMOVED (unlimited use): even with the inert
    # timing knob at 1, a long run must complete and never pause.
    novel = repo.create_novel("https://example.com/novel/b11", title="B11")
    chapters = seed_chapters(repo, novel, 12)
    # One correct canned reply per chapter: the wrong-chapter guard (Phase 4)
    # legitimately rejects a summary that names a different chapter.
    provider = FakeProvider(responses=[ok_response(i) for i in range(1, 13)])
    guard = make_guard(config, vclock, daily_quota=1)
    job = repo.create_job(novel.id, 1, 12, OutputMode.SUMMARY)

    result = await run(repo, novel, chapters, provider, guard, job=job)

    assert result.quota_paused is False
    assert result.groups_processed == 2
    assert result.saved == 12  # the whole range — nothing pauses anymore

    fresh = repo.get_job(job.id)
    assert fresh.status != JobStatus.PAUSED
    logs = [log.message for log in repo.list_job_logs(job.id)]
    assert not any("daily quota exhausted" in m for m in logs)


async def test_circuit_opens_after_three_consecutive_failures(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b12", title="B12")
    chapters = seed_chapters(repo, novel, 10)
    err = ResponseTimeoutError("no completion signal")
    provider = FakeProvider(responses=[err])  # every wait fails
    guard = make_guard(config, vclock)
    job = repo.create_job(novel.id, 1, 10, OutputMode.SUMMARY)

    result = await run(repo, novel, chapters, provider, guard, job=job)

    # Chapters 1–3 fail (3rd consecutive failure trips the breaker); the
    # in-flight chapter 4 is aborted unprocessed; the run pauses.
    assert result.circuit_paused is True
    assert result.failed == 3
    assert [o.chapter_index for o in result.outcomes] == [1, 2, 3]

    fresh = repo.get_job(job.id)
    assert fresh.status == JobStatus.PAUSED
    logs = [log.message for log in repo.list_job_logs(job.id)]
    assert any("circuit breaker" in m for m in logs)
    # Chapter 4 was never marked — resume re-collects it.
    ch4 = repo.get_chapters(novel.id, start=4, end=4)[0]
    assert ch4.summary_status == SummaryStatus.PENDING


async def test_captcha_failure_pauses_job_immediately(repo, config, vclock):
    from summarizer.errors import CaptchaRequiredError

    novel = repo.create_novel("https://example.com/novel/b13", title="B13")
    chapters = seed_chapters(repo, novel, 3)
    provider = FakeProvider(responses=[CaptchaRequiredError("verify you are human")])
    guard = make_guard(config, vclock)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    result = await run(repo, novel, chapters, provider, guard, job=job)

    assert result.circuit_paused is True
    assert result.outcomes == []  # aborted before any chapter was marked
    fresh = repo.get_job(job.id)
    assert fresh.status == JobStatus.PAUSED
    logs = [log.message for log in repo.list_job_logs(job.id)]
    assert any("CAPTCHA" in m or "captcha" in m for m in logs)
    assert guard.circuit_open


# ---------------------------------------------------------------------------
# Job row write-then-run + logs
# ---------------------------------------------------------------------------


async def test_job_row_tracks_current_chapter(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b14", title="B14")
    chapters = seed_chapters(repo, novel, 4)
    provider = FakeProvider(responses=[ok_response(i) for i in (1, 2, 3, 4)])
    guard = make_guard(config, vclock)
    job = repo.create_job(novel.id, 1, 4, OutputMode.SUMMARY)

    result = await run(repo, novel, chapters, provider, guard, job=job)

    fresh = repo.get_job(job.id)
    assert fresh.current_chapter_index == 4  # write-then-run advanced it
    assert fresh.status == JobStatus.SUMMARIZING  # phase completion is the runner's job


# ---------------------------------------------------------------------------
# Glossary injection
# ---------------------------------------------------------------------------


async def test_prompts_carry_glossary_and_learned_terms(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b15", title="B15")
    # Phase 4: the glossary is opt-in per novel and defaults OFF (hard rule 3).
    repo.update_novel_quality(novel.id, glossary_enabled=1)
    repo.upsert_glossary_term(
        novel.id, "Eldoria", definition="the capital city", term_type="place", first_seen_chapter=0
    )
    chapters = seed_chapters(repo, novel, 2)

    class CapturingProvider(FakeProvider):
        def __init__(self, responses):
            super().__init__(responses=responses)
            self.prompts = []

        async def send_message(self, page, text):
            self.prompts.append(text)
            await super().send_message(page, text)

    learned = (
        "Kael Thorn arrives at the gates and is denied entry by the guard "
        "captain, who recognises the sigil on his blade."
    )
    provider = CapturingProvider(responses=[learned, ok_response(2)])
    guard = make_guard(config, vclock)

    await run(repo, novel, chapters, provider, guard)

    known_header = "Known terms for this novel:"
    assert known_header in provider.prompts[0]
    assert "- Place: Eldoria — the capital city" in provider.prompts[0]
    # The term learned from chapter 1's summary is injected into chapter 2.
    assert "Kael Thorn" in provider.prompts[1]
    glossary = {t.term for t in repo.get_glossary(novel.id)}
    assert "Kael Thorn" in glossary


# ---------------------------------------------------------------------------
# Input collection
# ---------------------------------------------------------------------------


def test_collect_summarizable_chapters_rules(repo):
    novel = repo.create_novel("https://example.com/novel/b16", title="B16")
    # 1: eligible (SCRAPED + PENDING)
    repo.upsert_chapter(novel.id, 1, cleaned_text="a")
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    # 2: already summarized — skipped
    repo.upsert_chapter(novel.id, 2, cleaned_text="b")
    repo.update_chapter_scrape_status(novel.id, 2, ScrapeStatus.SCRAPED)
    repo.update_chapter_summary(novel.id, 2, "done summary")
    # 3: not scraped — skipped
    repo.upsert_chapter(novel.id, 3, cleaned_text="c")
    # 4: SCRAPED + FAILED — eligible again (retry-failed re-collects it)
    repo.upsert_chapter(novel.id, 4, cleaned_text="d")
    repo.update_chapter_scrape_status(novel.id, 4, ScrapeStatus.SCRAPED)
    repo.update_chapter_summary(
        repo.get_chapters(novel.id)[0].novel_id, 4, "", SummaryStatus.FAILED,
        error_code="EXTRACT_TIMEOUT",
    )
    # 5: scrape failed — skipped
    repo.upsert_chapter(novel.id, 5, cleaned_text="e")
    repo.update_chapter_scrape_status(novel.id, 5, ScrapeStatus.FAILED)
    # 6: previously skipped — retried when included in a new job
    repo.upsert_chapter(novel.id, 6, cleaned_text="f")
    repo.update_chapter_scrape_status(novel.id, 6, ScrapeStatus.SCRAPED)
    repo.update_chapter_summary(novel.id, 6, "", SummaryStatus.SKIPPED)

    collected = collect_summarizable_chapters(repo, novel.id, 1, 6)
    assert [c.chapter_index for c in collected] == [1, 4, 6]


async def test_summarize_range_uses_collection(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b17", title="B17")
    seed_chapters(repo, novel, 4)
    repo.update_chapter_summary(novel.id, 2, "already summarized")
    provider = FakeProvider(responses=[ok_response(1), ok_response(3), ok_response(4)])
    guard = make_guard(config, vclock)
    job = repo.create_job(novel.id, 1, 4, OutputMode.SUMMARY)

    result = await summarize_range(
        repo, novel.id, job.id, 1, 4, provider=provider, guard=guard, config=config
    )

    assert result.chapters_total == 3  # chapter 2 skipped from input
    assert result.saved == 3


# ---------------------------------------------------------------------------
# Misc contracts
# ---------------------------------------------------------------------------


async def test_empty_input_opens_no_chat(repo, config, vclock):
    provider = FakeProvider()
    guard = make_guard(config, vclock)
    result = await summarize_chapters(
        [], repo=repo, novel_id=1, provider=provider, guard=guard
    )
    assert result.chapters_total == 0
    assert result.groups_total == 0
    assert provider.created_pages == []


async def test_unknown_template_rejected(repo, config, vclock):
    with pytest.raises(ValueError):
        await summarize_chapters(
            [], repo=repo, novel_id=1, provider=FakeProvider(),
            guard=make_guard(config, vclock), prompt_template="nope",
        )


async def test_progress_events_sequence(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/b18", title="B18")
    chapters = seed_chapters(repo, novel, 3)
    provider = FakeProvider(responses=[ok_response(i) for i in (1, 2, 3)])
    guard = make_guard(config, vclock)
    events = []

    await run(repo, novel, chapters, provider, guard, on_progress=events.append)

    kinds = [e["event"] for e in events]
    assert kinds[0] == "group_start"
    assert "chapter_start" in kinds and "chapter_saved" in kinds
    assert kinds[-1] == "group_end"
    starts = [e for e in events if e["event"] == "chapter_start"]
    assert [e["chapter_index"] for e in starts] == [1, 2, 3]  # ascending order


# ---------------------------------------------------------------------------
# Phase 4 — presets, strict contract, corrective retries, batching, splitting
# ---------------------------------------------------------------------------


async def test_preset_contract_is_parsed_and_versioned(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/q1", title="Q1")
    chapters = seed_chapters(repo, novel, 1)
    # Per-novel presets were removed (Settings → Providers is the only
    # control); this run renders the built-in default preset.
    raw = (
        f"<summary>{ok_response(1)}</summary>\n"
        "<key_events>\n- trades at the ford\n</key_events>\n"
        "<characters>\n- hero — traveller\n</characters>"
    )
    provider = FakeProvider(responses=[raw])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.saved == 1
    prompt = provider.sent[0][1]
    assert "Summarize important parts only" in prompt
    assert "toward the estate of the grain magistrate" in prompt
    versions = repo.list_summary_versions(chapters[0].id)
    assert len(versions) == 1
    assert versions[0].preset == "default"
    assert versions[0].sections.key_events == ["trades at the ford"]
    assert versions[0].sections.characters == ["hero — traveller"]
    assert repo.get_chapter(novel.id, 1).summary_text == ok_response(1)


async def test_invalid_reply_gets_a_corrective_retry_in_the_same_chat(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/q2", title="Q2")
    chapters = seed_chapters(repo, novel, 1)
    provider = FakeProvider(responses=["Too short.", ok_response(1)])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.saved == 1
    assert len(provider.sent) == 2
    corrective = provider.sent[1][1]
    assert "rejected by the summary validator" in corrective
    assert "<summary>" in corrective
    assert len(repo.list_summary_versions(chapters[0].id)) == 1


async def test_retries_are_bounded_and_wrong_chapter_is_terminal(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/q3", title="Q3")
    chapters = seed_chapters(repo, novel, 1)
    repo.set_setting("summarizer.quality_retries", "1")
    provider = FakeProvider(responses=[f"<summary>Chapter 9: {ok_response(9)}</summary>"] * 6)
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.saved == 0 and result.failed == 1
    assert len(provider.sent) == 2  # first try + one corrective retry
    chapter = repo.get_chapter(novel.id, 1)
    assert chapter.error_code == "VALIDATION_ERROR_MARKER"
    assert chapter.error_message.startswith("wrong_chapter:")
    assert repo.list_summary_versions(chapters[0].id) == []


async def test_opt_in_batching_packs_two_chapters_in_one_message(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/q4", title="Q4")
    chapters = seed_chapters(repo, novel, 2)
    repo.update_novel_quality(novel.id, batching_enabled=1)
    raw = (
        '<chapter index="1">\n<summary>The hero crosses the ford in chapter 1, '
        'trades bread for gossip and follows the shrine markings north toward '
        'the magistrate estate.</summary></chapter>'
        '<chapter index="2">\n<summary>The hero reaches the shrine in chapter 2, '
        'reads the wall markings and learns who watches the mountain pass '
        'this season.</summary></chapter>'
    )
    provider = FakeProvider(responses=[raw])
    guard = make_guard(config, vclock)

    result = await run(repo, novel, chapters, provider, guard)

    assert result.saved == 2
    assert len(provider.sent) == 1
    assert '<chapter index="1"' in provider.sent[0][1]
    assert repo.get_chapter(novel.id, 1).summary_status.value == "SUMMARIZED"
    assert repo.get_chapter(novel.id, 2).summary_status.value == "SUMMARIZED"
    assert len(repo.list_summary_versions(chapters[0].id)) == 1
    assert len(repo.list_summary_versions(chapters[1].id)) == 1


async def test_long_chapter_is_split_and_merged_from_parts_only(repo, config, vclock):
    novel = repo.create_novel("https://example.com/novel/q5", title="Q5")
    chapter = repo.upsert_chapter(
        novel.id,
        1,
        title="Chapter 1",
        cleaned_text="\n\n".join(chapter_text(1) for _ in range(6)),
    )
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    repo.set_setting("summarizer.long_chapter_chars", "600")
    repo.set_setting("summarizer.part_chars", "600")
    provider = FakeProvider(
        responses=[
            "The hero sets out at dawn and crosses the valley of stone markers.",
            "He trades at the ford and hears gossip about the mountain pass.",
            "The shrine wall points him toward the grain magistrate's estate.",
            ok_response(1),
        ]
    )
    guard = make_guard(config, vclock)

    result = await run(repo, novel, [chapter], provider, guard)

    assert result.saved == 1
    assert len(provider.sent) == 4  # 3 parts + 1 merge
    merge_prompt = provider.sent[-1][1]
    assert "Merge them into a single summary" in merge_prompt
    assert "<part index=\"1\">" in merge_prompt
    assert "valley of stone markers" in merge_prompt
    # The full chapter body is NOT sent to the merge pass.
    assert merge_prompt.count(chapter_text(1)) == 0
    versions = repo.list_summary_versions(chapter.id)
    assert versions[0].source == "merge"
    assert repo.get_chapter(novel.id, 1).summary_text == ok_response(1)
