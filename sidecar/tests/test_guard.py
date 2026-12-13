"""Tests for the anti-abuse guard (B3).

All time is virtual (VirtualClock) — the guard's clock/wall_clock/sleeper/
jitter injections make interval, cooldown, quota, circuit and cache behavior
fully deterministic with zero real waiting.
"""

from __future__ import annotations

import pytest

from summarizer.config import parse_provider_config
from summarizer.errors import (
    AccessBlockedError,
    CaptchaRequiredError,
    CircuitOpenError,
    EmptyResponseError,
    QuotaExhaustedError,
    ResponseTimeoutError,
)
from summarizer.guard import (
    CACHE_TTL_SECONDS,
    CIRCUIT_FAILURE_THRESHOLD,
    QUOTA_COUNT_KEY,
    QUOTA_DATE_KEY,
    AntiAbuseGuard,
    clear_persisted_quota,
)


@pytest.fixture()
def config():
    return parse_provider_config(None)


@pytest.fixture()
def vclock():
    from tests.fake_browser import VirtualClock

    return VirtualClock()


@pytest.fixture(autouse=True)
def _clean_answer_cache():
    """The answer cache is process-global — keep tests independent."""
    AntiAbuseGuard.clear_answer_cache()
    yield
    AntiAbuseGuard.clear_answer_cache()


def make_guard(config, repo=None, vclock=None, jitter=0.0, **kw):
    from tests.fake_browser import VirtualClock

    vclock = vclock or VirtualClock()
    return AntiAbuseGuard(
        config,
        repo,
        clock=vclock,
        wall_clock=vclock,
        sleeper=vclock.virtual_sleeper(),
        jitter_sampler=(lambda: jitter),
        **kw,
    )


# ---------------------------------------------------------------------------
# Minimum send interval
# ---------------------------------------------------------------------------


async def test_first_send_does_not_wait(config, vclock):
    guard = make_guard(config, vclock=vclock)
    await guard.before_send()
    assert vclock.now == 0.0  # no sleeping before the first send
    assert guard.sends_made == 1


async def test_second_send_waits_min_interval(config, vclock):
    guard = make_guard(config, vclock=vclock)
    await guard.before_send()
    vclock.advance(5.0)  # only 5s elapsed — below the 20s minimum
    await guard.before_send()
    # 20s interval (jitter 0) − 5s elapsed = 15s of virtual sleep.
    assert vclock.now == pytest.approx(20.0)
    assert guard.sends_made == 2


async def test_jitter_extends_the_interval(config, vclock):
    guard = make_guard(config, vclock=vclock, jitter=8.0)
    await guard.before_send()
    vclock.advance(20.0)  # exactly the base interval — jitter still owed
    await guard.before_send()
    assert vclock.now == pytest.approx(28.0)  # 20 + 8


async def test_send_spacing_is_global_across_chats(config, vclock):
    """The gate is per run, not per chat — no reset on chat boundaries."""
    guard = make_guard(config, vclock=vclock)
    await guard.before_send()
    guard.on_chat_created()  # a new chat must not reset the send clock
    vclock.advance(2.0)
    await guard.before_send()
    assert vclock.now == pytest.approx(20.0)


# ---------------------------------------------------------------------------
# Chat cooldown
# ---------------------------------------------------------------------------


async def test_cooldown_after_cooldown_calls_chats(config, vclock):
    config.timing.cooldown_calls = 3
    config.timing.cooldown_seconds = 180
    guard = make_guard(config, vclock=vclock)

    for _ in range(3):
        await guard.before_chat_create()
        guard.on_chat_created()
    assert vclock.now == 0.0  # chats 1–3: no cooldown yet
    assert guard.cooldowns_applied == 0

    await guard.before_chat_create()  # chat 4 → long cooldown
    assert vclock.now == pytest.approx(180.0)
    assert guard.chats_since_cooldown == 0  # counter reset
    assert guard.cooldowns_applied == 1


async def test_cooldown_counter_resets_after_cooldown(config, vclock):
    config.timing.cooldown_calls = 2
    config.timing.cooldown_seconds = 10
    guard = make_guard(config, vclock=vclock)
    for _ in range(2):
        await guard.before_chat_create()
        guard.on_chat_created()
    await guard.before_chat_create()  # trips the cooldown
    await guard.before_chat_create()  # next chat — no second cooldown
    assert vclock.now == pytest.approx(10.0)


async def test_quota_check_never_raises_when_exhausted(config, vclock):
    # The daily quota was REMOVED (unlimited use): the gate is a no-op and
    # can never pause a run, no matter how far the counter is over the
    # (inert) configured value.
    config.timing.daily_quota = 2
    guard = make_guard(config, vclock=vclock)
    guard.on_chat_created()
    guard.on_chat_created()
    guard.check_daily_quota()  # must not raise
    guard.on_chat_created()
    guard.check_daily_quota()  # still must not raise
    assert guard._chats_today == 3


# ---------------------------------------------------------------------------
# Daily quota persistence (restart-safe, UTC calendar day)
# ---------------------------------------------------------------------------


def test_quota_persists_via_settings(repo, config, vclock):
    guard = make_guard(config, repo=repo, vclock=vclock)
    guard.on_chat_created()
    guard.on_chat_created()
    stored = repo.get_setting(QUOTA_COUNT_KEY)
    assert stored is not None
    assert stored.value == "2"
    date_row = repo.get_setting(QUOTA_DATE_KEY)
    assert date_row is not None and date_row.value  # YYYY-MM-DD JSON string


def test_quota_reloads_across_guard_instances(repo, config, vclock):
    first = make_guard(config, repo=repo, vclock=vclock)
    first.on_chat_created()
    second = make_guard(config, repo=repo, vclock=vclock)
    assert second._chats_today == 1
    config.timing.daily_quota = 1
    second.check_daily_quota()  # must not raise — the quota is no longer enforced


def test_quota_resets_on_new_utc_day(repo, config, vclock):
    guard = make_guard(config, repo=repo, vclock=vclock)
    guard.on_chat_created()
    vclock.advance(86_400)  # next UTC day
    guard.check_daily_quota()  # must not raise
    assert guard._chats_today == 0


def test_clear_persisted_quota(repo, config):
    guard = make_guard(config, repo=repo)
    guard.on_chat_created()
    clear_persisted_quota(repo)
    fresh = make_guard(config, repo=repo)
    assert fresh._chats_today == 0


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------


async def test_circuit_opens_after_three_consecutive_failures(config, vclock):
    guard = make_guard(config, vclock=vclock)
    guard.record_failure(ResponseTimeoutError("t1"))
    guard.record_failure(EmptyResponseError("t2"))
    guard.check_circuit()  # two failures — still closed
    assert guard.record_failure(ResponseTimeoutError("t3")) is True
    assert guard.circuit_open
    with pytest.raises(CircuitOpenError):
        guard.check_circuit()
    with pytest.raises(CircuitOpenError):
        await guard.before_send()


def test_success_resets_consecutive_failures(config):
    guard = make_guard(config)
    guard.record_failure(ResponseTimeoutError("t1"))
    guard.record_failure(EmptyResponseError("t2"))
    guard.record_success()
    assert guard.consecutive_failures == 0
    guard.record_failure(ResponseTimeoutError("t3"))
    guard.record_failure(EmptyResponseError("t4"))
    assert not guard.circuit_open  # never reached 3 consecutive again


@pytest.mark.parametrize(
    "error_cls",
    [CaptchaRequiredError, AccessBlockedError],
)
def test_human_step_errors_trip_circuit_immediately(config, error_cls):
    guard = make_guard(config)
    tripped = guard.record_failure(error_cls("wall shown"))
    assert tripped is True
    assert guard.circuit_open
    assert "human" in (guard.circuit_reason or "").lower()


def test_reset_circuit(config):
    guard = make_guard(config)
    guard.record_failure(CaptchaRequiredError("captcha"))
    guard.reset_circuit()
    assert not guard.circuit_open
    assert guard.consecutive_failures == 0
    guard.check_circuit()  # no raise


def test_threshold_is_three(config):
    assert CIRCUIT_FAILURE_THRESHOLD == 3


# ---------------------------------------------------------------------------
# Answer cache
# ---------------------------------------------------------------------------


def test_cache_roundtrip_and_ttl(config, vclock):
    guard = make_guard(config, vclock=vclock)
    guard.cache_put("prompt A", "chapter A", "response A")
    assert guard.cache_get("prompt A", "chapter A") == "response A"
    assert guard.cache_hits == 1

    vclock.advance(CACHE_TTL_SECONDS + 1)
    assert guard.cache_get("prompt A", "chapter A") is None  # expired


def test_cache_keys_on_prompt_and_chapter(config):
    guard = make_guard(config)
    guard.cache_put("prompt", "chapter 1 text", "response")
    assert guard.cache_get("prompt", "chapter 1 text") == "response"
    assert guard.cache_get("prompt", "chapter 2 DIFFERENT") is None
    assert guard.cache_get("PROMPT case", "chapter 1 text") is None


def test_clear_answer_cache(config):
    guard = make_guard(config)
    guard.cache_put("p", "c", "r")
    assert AntiAbuseGuard.clear_answer_cache() >= 1  # shared module cache
    assert guard.cache_get("p", "c") is None


# ---------------------------------------------------------------------------
# usage_snapshot → GET /api/summarizer/limits
# ---------------------------------------------------------------------------


def test_usage_snapshot_fields(config, repo, vclock):
    config.timing.daily_quota = 40
    guard = make_guard(config, repo=repo, vclock=vclock)
    guard.on_chat_created()
    guard.on_chat_created()
    guard.sends_made = 7  # simulate sends
    guard.record_failure(ResponseTimeoutError("x"))

    snap = guard.usage_snapshot()
    assert snap["provider_name"] == "user-custom-chat"
    assert snap["chats_created_today"] == 2
    assert snap["quota_remaining"] == 38
    assert snap["sends_made"] == 7
    assert snap["chats_since_cooldown"] == 2
    assert snap["circuit_open"] is False
    assert snap["consecutive_failures"] == 1
    assert snap["daily_quota"] == 40
    assert snap["quota_date"]  # YYYY-MM-DD
    assert len(snap["quota_date"]) == 10


def test_usage_snapshot_without_repo(config, vclock):
    guard = make_guard(config, vclock=vclock)
    snap = guard.usage_snapshot()
    assert snap["chats_created_today"] == 0
    assert snap["quota_remaining"] == config.timing.daily_quota
