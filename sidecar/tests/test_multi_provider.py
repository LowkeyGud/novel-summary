"""Multi-provider job mode: lane splitting, snapshot allocations, and
per-provider pause isolation in the batcher.

A multi-provider job splits its TOTAL tab count across the selected
providers (10 tabs / 2 providers -> 5+5, / 3 -> 4+3+3 with the
remainder going to the first-selected providers), runs one provider
instance + guard per provider, claims chapter groups dynamically
from a shared queue, and pauses only the lanes of a provider that
hits a wall — healthy providers drain the queue.
"""

from __future__ import annotations

import asyncio

import pytest

from contracts.entities import CreateJobRequest, OutputMode, SummaryStatus
from jobs.snapshot import resolve_job_snapshot
from summarizer.batcher import ProviderGroupSpec, summarize_chapters
from summarizer.config import parse_provider_config
from summarizer.errors import CaptchaRequiredError
from summarizer.lanes import split_lanes
from tests.fake_browser import FakeProvider, VirtualClock
from tests.test_batcher import chapter_text, ok_response, seed_chapters


@pytest.fixture()
def vclock():
    return VirtualClock()


@pytest.fixture(autouse=True)
def _clean_answer_cache():
    from summarizer.guard import AntiAbuseGuard

    AntiAbuseGuard.clear_answer_cache()
    yield
    AntiAbuseGuard.clear_answer_cache()


class YieldingFakeProvider(FakeProvider):
    async def send_message(self, page, text) -> None:
        await asyncio.sleep(0)
        await super().send_message(page, text)


def _config(provider_id: str):
    cfg = parse_provider_config(None)
    cfg.timing.min_interval_seconds = 0
    return cfg.model_copy(update={"id": provider_id, "name": provider_id})


def _guard_factory(vclock):
    from summarizer.guard import AntiAbuseGuard

    def make(config):
        return AntiAbuseGuard(
            config,
            None,
            clock=vclock,
            wall_clock=vclock,
            sleeper=vclock.virtual_sleeper(),
            jitter_sampler=lambda: 0.0,
        )

    return make


def _specs(vclock, providers):
    """providers: [(provider_id, lanes, responses)] -> (specs, factories, made)."""
    made: dict[str, YieldingFakeProvider] = {}

    def provider_factory(config):
        pid = config.id
        responses = next(r for (p, _lanes, r) in providers if p == pid)
        made[pid] = YieldingFakeProvider(responses=responses)
        return made[pid]

    specs = [
        ProviderGroupSpec(provider_id=pid, config=_config(pid), lanes=lanes, custom_directive="Summarize.")
        for (pid, lanes, _r) in providers
    ]
    return specs, provider_factory, made


# ---------------------------------------------------------------------------
# Lane splitting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "total,ids,expected",
    [
        (10, ["chatgpt", "gemini"], {"chatgpt": 5, "gemini": 5}),
        (10, ["a", "b", "c"], {"a": 4, "b": 3, "c": 3}),
        (3, ["a", "b", "c"], {"a": 1, "b": 1, "c": 1}),
        (2, ["a", "b", "c"], {"a": 1, "b": 1, "c": 0}),
        (1, ["a", "b"], {"a": 1, "b": 0}),
        (7, ["a"], {"a": 7}),
        (10, [], {}),
        (10, ["a", "a", "b"], {"a": 5, "b": 5}),
    ],
)
def test_split_lanes(total, ids, expected):
    assert split_lanes(total, ids) == expected


# ---------------------------------------------------------------------------
# Snapshot resolution
# ---------------------------------------------------------------------------


def _req(novel_id: int, **kw) -> CreateJobRequest:
    return CreateJobRequest(
        novel_id=novel_id,
        start_chapter_index=1,
        end_chapter_index=2,
        output_mode=OutputMode.SUMMARY,
        **kw,
    )


def test_snapshot_splits_total_lanes_across_providers(repo):
    novel = repo.create_novel("https://example.com/novel/mp1", title="MP1")

    snap = resolve_job_snapshot(
        repo, _req(novel.id, provider_ids=["chatgpt", "gemini"], lanes=10)
    )

    assert snap.lanes == 10
    assert snap.provider_id == "chatgpt"  # legacy primary = first selected
    assert snap.provider_ids == ["chatgpt", "gemini"]
    assert [(a.provider_id, a.lanes) for a in snap.provider_allocation] == [
        ("chatgpt", 5),
        ("gemini", 5),
    ]
    assert all(a.profile_hash for a in snap.provider_allocation)
    assert snap.provider_allocation[0].browser_id != snap.provider_allocation[1].browser_id


def test_snapshot_three_providers_remainder_to_first(repo):
    novel = repo.create_novel("https://example.com/novel/mp2", title="MP2")

    snap = resolve_job_snapshot(
        repo, _req(novel.id, provider_ids=["chatgpt", "gemini", "deepseek"], lanes=10)
    )

    assert [(a.provider_id, a.lanes) for a in snap.provider_allocation] == [
        ("chatgpt", 4),
        ("gemini", 3),
        ("deepseek", 3),
    ]


def test_snapshot_per_job_lanes_override_global(repo):
    novel = repo.create_novel("https://example.com/novel/mp3", title="MP3")
    repo.set_setting("summarizer.parallel_lanes", "20")

    snap = resolve_job_snapshot(repo, _req(novel.id, lanes=6))

    assert snap.lanes == 6
    assert [(a.provider_id, a.lanes) for a in snap.provider_allocation] == [(snap.provider_id, 6)]


def test_snapshot_drops_zero_lane_providers(repo):
    novel = repo.create_novel("https://example.com/novel/mp4", title="MP4")

    snap = resolve_job_snapshot(
        repo, _req(novel.id, provider_ids=["chatgpt", "gemini", "deepseek"], lanes=2)
    )

    assert [a.provider_id for a in snap.provider_allocation] == ["chatgpt", "gemini"]
    assert snap.provider_ids == ["chatgpt", "gemini"]


def test_snapshot_unknown_provider_raises(repo):
    novel = repo.create_novel("https://example.com/novel/mp5", title="MP5")

    with pytest.raises(ValueError, match="no-such-provider"):
        resolve_job_snapshot(repo, _req(novel.id, provider_ids=["no-such-provider"], lanes=4))


def test_snapshot_dedupes_provider_ids(repo):
    novel = repo.create_novel("https://example.com/novel/mp6", title="MP6")

    snap = resolve_job_snapshot(
        repo, _req(novel.id, provider_ids=["chatgpt", "chatgpt", "gemini"], lanes=4)
    )

    assert snap.provider_ids == ["chatgpt", "gemini"]
    assert [(a.provider_id, a.lanes) for a in snap.provider_allocation] == [
        ("chatgpt", 2),
        ("gemini", 2),
    ]


# ---------------------------------------------------------------------------
# Batcher: concurrent groups + pause isolation
# ---------------------------------------------------------------------------


async def test_multi_provider_run_saves_all_chapters(repo, vclock, monkeypatch):
    import summarizer.batcher as batcher_mod

    monkeypatch.setattr(batcher_mod, "PARALLEL_OPEN_STAGGER_SECONDS", 0)
    novel = repo.create_novel("https://example.com/novel/mp7", title="MP7")
    chapters = seed_chapters(repo, novel, 8)
    providers = [
        ("chatgpt", 2, [ok_response(i) for i in range(1, 9)]),
        ("gemini", 2, [ok_response(i) for i in range(1, 9)]),
    ]
    specs, provider_factory, made = _specs(vclock, providers)

    result = await summarize_chapters(
        chapters,
        repo=repo,
        novel_id=novel.id,
        provider_groups=specs,
        provider_factory=provider_factory,
        guard_factory=_guard_factory(vclock),
        parallel_tabs=4,
    )

    assert not result.paused
    assert not result.provider_pauses
    assert result.saved == 8
    assert result.failed == 0
    # Both providers really ran (each opened at least one chat).
    assert set(made) == {"chatgpt", "gemini"}
    assert all(made[p].created_pages for p in made)
    workers = {o.worker for o in result.outcomes}
    assert any(w and w.startswith("chatgpt:") for w in workers)
    assert any(w and w.startswith("gemini:") for w in workers)
    stored = repo.get_chapters(novel.id)
    assert all(c.summary_status == SummaryStatus.SUMMARIZED for c in stored)


async def test_one_provider_captcha_pauses_only_its_lanes(repo, vclock, monkeypatch):
    import summarizer.batcher as batcher_mod

    monkeypatch.setattr(batcher_mod, "PARALLEL_OPEN_STAGGER_SECONDS", 0)
    novel = repo.create_novel("https://example.com/novel/mp8", title="MP8")
    chapters = seed_chapters(repo, novel, 8)
    job = repo.create_job(novel.id, 1, 8, OutputMode.SUMMARY)
    providers = [
        ("chatgpt", 2, [CaptchaRequiredError("CAPTCHA shown")]),
        ("gemini", 2, [ok_response(i) for i in range(1, 9)]),
    ]
    specs, provider_factory, made = _specs(vclock, providers)

    result = await summarize_chapters(
        chapters,
        repo=repo,
        novel_id=novel.id,
        job_id=job.id,
        provider_groups=specs,
        provider_factory=provider_factory,
        guard_factory=_guard_factory(vclock),
        parallel_tabs=4,
    )

    # The healthy provider drained the shared queue; the job is NOT paused.
    assert not result.paused
    assert result.saved == 8
    assert set(result.provider_pauses) == {"chatgpt"}
    assert result.provider_pauses["chatgpt"].code == "captcha_required"
    stored = repo.get_chapters(novel.id)
    assert all(c.summary_status == SummaryStatus.SUMMARIZED for c in stored)
    # Only the captcha'd provider's chats were torn down mid-run; gemini's
    # lanes closed theirs normally at the end too — both have closes, but
    # gemini saved chapters (its sends happened).
    assert made["gemini"].sent


async def test_all_providers_paused_pauses_the_run(repo, vclock, monkeypatch):
    import summarizer.batcher as batcher_mod

    monkeypatch.setattr(batcher_mod, "PARALLEL_OPEN_STAGGER_SECONDS", 0)
    novel = repo.create_novel("https://example.com/novel/mp9", title="MP9")
    chapters = seed_chapters(repo, novel, 8)
    job = repo.create_job(novel.id, 1, 8, OutputMode.SUMMARY)
    providers = [
        ("chatgpt", 2, [CaptchaRequiredError("CAPTCHA shown")]),
        ("gemini", 2, [CaptchaRequiredError("CAPTCHA shown")]),
    ]
    specs, provider_factory, _made = _specs(vclock, providers)

    result = await summarize_chapters(
        chapters,
        repo=repo,
        novel_id=novel.id,
        job_id=job.id,
        provider_groups=specs,
        provider_factory=provider_factory,
        guard_factory=_guard_factory(vclock),
        parallel_tabs=4,
    )

    assert result.paused
    assert result.all_providers_paused
    assert set(result.provider_pauses) == {"chatgpt", "gemini"}
    assert result.saved == 0
    stored = repo.get_chapters(novel.id)
    assert all(c.summary_status == SummaryStatus.PENDING for c in stored)
    assert repo.get_job(job.id).status.value == "PAUSED"
